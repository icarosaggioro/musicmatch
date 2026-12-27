"""CuratorService: the Mood Curator's use cases, shared by /curate, /define, /why and a future GUI (ADR 0024).

Reads the catalog, the analysis and the play history, lets the pure modules of musicmatch.curator
do the thinking, and takes care of what only the real library can tell: files that are gone and
copies of a recording that only their fingerprints give away. Needs no network and no AI model.
"""

import logging
from typing import Dict, List, Optional

import numpy as np

from musicmatch.curator.checker import check_set
from musicmatch.curator.library import CuratorLibrary
from musicmatch.curator.memory import remember
from musicmatch.curator.planner import describe_picks, find_loosenings, fitting_tracks, plan_set
from musicmatch.curator.request import RequestError, check_definition, parse_request
from musicmatch.curator.search import MIN_TRACK_SECONDS, longest_track_seconds
from musicmatch.domain.curation import (
    MAX_ENERGY_TOLERANCE,
    CuratedSet,
    CurationRequest,
    CurationResult,
    MoodDefinition,
)
from musicmatch.domain.models import Track
from musicmatch.domain.text import fold_text
from musicmatch.dsp.fingerprint import (
    DEFAULT_MATCH_BER,
    FINGERPRINT_ALGORITHM,
    MIN_OVERLAP_FRAMES,
    find_similar_pairs,
    fingerprint_from_bytes,
)
from musicmatch.services.analysis import DURATION_TOLERANCE_RATIO, DURATION_TOLERANCE_SECONDS
from musicmatch.services.player import is_track_available
from musicmatch.storage.curation_repo import SQLiteCurationRepository
from musicmatch.storage.sqlite_repo import SQLiteTrackRepository

logger = logging.getLogger(__name__)


class CuratorService:
    def __init__(self, repository: SQLiteTrackRepository) -> None:
        self.repo = repository
        self.store = SQLiteCurationRepository(repository.conn)

    # -- sets --------------------------------------------------------------------
    def parse(self, text: str) -> CurationRequest:
        """Raises RequestError, with the position of the problem."""
        return parse_request(text, {fold_text(d.word): d.constraints for d in self.store.list_definitions()})

    def library(self) -> CuratorLibrary:
        features = self.store.load_features()
        plays = self.store.load_plays()
        memory = {f.track_id: remember(plays[f.track_id], f.seconds) for f in features if f.track_id in plays}
        return CuratorLibrary(features, memory)

    def curate(self, text: str) -> CurationResult:
        """Builds the set of a request. Raises RequestError."""
        request = self.parse(text)
        library = self.library()
        tracks: Dict[str, Track] = {}
        indices = self._plan(request, library, tracks)
        sure, perhaps = fitting_tracks(request, library)
        result = CurationResult(
            request=request,
            candidates=int(((sure | perhaps) & ~np.isnan(library.energy.score)).sum()),
            pending_analysis=self.repo.count_pending_analysis(),
            missing_files=int((~library.playable).sum()),
        )
        if indices is None:
            result.loosen = find_loosenings(request, library)
            return result
        result.picks = describe_picks(request, library, indices, tracks)
        result.report = check_set(request, result.picks)
        if not result.report.ok:  # a bug in the search: never hand out a set that breaks its promises
            raise RuntimeError(f"The curator built an invalid set for {text!r}: {result.report.violations}")
        return result

    def remember_set(self, result: CurationResult) -> None:
        """The set went to the play queue: it is the one /why talks about from now on."""
        self.store.save_last_set(result.request, result.picks)

    def _plan(self, request: CurationRequest, library: CuratorLibrary, tracks: Dict[str, Track]) -> Optional[List[int]]:
        """Plans until the set has no missing file and no two copies of a recording; the library
        learns from each attempt, so this ends. `tracks` receives the catalog entries of the set."""
        files_checked = False
        while True:
            indices = plan_set(request, library)
            if indices is None:
                return None
            tracks.update((t.id, t) for t in map(self.repo.get_track, (library.tracks[i].track_id for i in indices)))
            if not files_checked and not all(is_track_available(tracks[library.tracks[i].track_id]) for i in indices):
                # A disk is probably unplugged: look at every file once instead of failing one by one.
                self._leave_out_missing_files(library)
                files_checked = True
            elif not self._merge_copies(library, indices):
                return indices

    def _leave_out_missing_files(self, library: CuratorLibrary) -> None:
        missing = [t.id for t in self.repo.get_all_tracks() if t.id in library.index and not is_track_available(t)]
        library.leave_out(missing)
        logger.info("Curator: %d track(s) left out, their files are not on disk", len(missing))

    def _merge_copies(self, library: CuratorLibrary, indices: List[int]) -> bool:
        """True when two tracks of the set turned out to be the same recording (ADR 0014). Comparing only
        the tracks of the set takes milliseconds; the whole library would take half a minute."""
        blobs = self.store.load_fingerprints([library.tracks[i].track_id for i in indices], FINGERPRINT_ALGORITHM)
        known = [i for i in indices if len(blobs.get(library.tracks[i].track_id, b"")) // 4 >= MIN_OVERLAP_FRAMES]
        matches = find_similar_pairs(
            [fingerprint_from_bytes(blobs[library.tracks[i].track_id]) for i in known],
            [library.tracks[i].seconds for i in known],
            max_ber=DEFAULT_MATCH_BER,
            duration_tolerance_seconds=DURATION_TOLERANCE_SECONDS,
            duration_tolerance_ratio=DURATION_TOLERANCE_RATIO,
        ) if len(known) > 1 else []
        for match in matches:
            library.same_recording(known[match.index_a], known[match.index_b])
        return bool(matches)

    # -- explanations --------------------------------------------------------------
    def last_set(self) -> Optional[CuratedSet]:
        return self.store.load_last_set()

    def energy_of(self, track_id: str) -> Optional[float]:
        """Energy of a track (0..1) within the library as it is now; None until it is analysed."""
        library = self.library()
        index = library.index.get(track_id)
        if index is None or np.isnan(library.energy.score[index]):
            return None
        return float(library.energy.score[index])

    def why_not(self, track: Track, last: CuratedSet) -> List[str]:
        """Why a track is not in the last set."""
        request, library = last.request, self.library()
        index = library.index.get(track.id)
        if not is_track_available(track):
            return ["O arquivo não está disponível no disco."]
        if index is None:
            return ["A análise acústica dela ainda não foi feita ou está desatualizada: rode /analyze."]
        features, energy = library.tracks[index], library.energy.score[index]
        if np.isnan(energy):
            return ["É silenciosa: não há como medir a energia."]
        reasons: List[str] = []
        sure, perhaps = fitting_tracks(request, library)
        if request.has_tempo and not (sure[index] or perhaps[index]):
            reasons.append("Não tem um andamento reconhecível." if features.bpm is None
                           else f"O andamento dela é {features.bpm:.0f} BPM, fora do que foi pedido.")
        elif request.has_tempo and perhaps[index]:
            others = " ou ".join(f"{bpm:.0f}" for bpm in library.alternatives[index])
            reasons.append(f"O andamento é duvidoso ({features.bpm:.0f} BPM, mas pode ser {others}): só entraria se faltassem faixas.")
        longest = longest_track_seconds(request.minutes)
        if not MIN_TRACK_SECONDS <= features.seconds <= longest:
            reasons.append(f"Dura {features.seconds / 60:.1f} min; neste set cabem faixas de 1 a {longest / 60:g} min.")
        if request.arc:
            low, high = min(request.arc) - MAX_ENERGY_TOLERANCE, max(request.arc) + MAX_ENERGY_TOLERANCE
            if not low <= energy <= high:
                reasons.append(f"A energia dela é {energy * 100:.0f}, longe do arco pedido "
                               f"({min(request.arc) * 100:.0f} a {max(request.arc) * 100:.0f}).")
        in_set = {library.recording[library.index[p.track.id]] for p in last.picks if p.track.id in library.index}
        if library.recording[index] in in_set:
            reasons.append("Outra cópia da mesma gravação está no set.")
        memory = library.memory[index]
        if not reasons:
            reasons.append("Ela serve para o pedido, mas outras combinaram melhor com o arco, as tonalidades e as vizinhas.")
            if memory.rest > 0:
                reasons.append(f"Foi ouvida há {memory.days_since_heard:.0f} dia(s): faixas recentes descansam por uma semana.")
            if memory.affinity < -0.1:
                reasons.append("O histórico pesa contra: ela costuma ser pulada.")
        return reasons

    # -- the user's words ------------------------------------------------------------
    def definitions(self) -> List[MoodDefinition]:
        return self.store.list_definitions()

    def define(self, word: str, constraints: str) -> None:
        """Saves a word after checking that it works. Raises RequestError."""
        others = {fold_text(d.word): d.constraints for d in self.store.list_definitions()}
        check_definition(word, constraints, others)
        self.store.save_definition(word, constraints)

    def undefine(self, word: str) -> bool:
        return self.store.delete_definition(word)


__all__ = ["CuratorService", "RequestError"]
