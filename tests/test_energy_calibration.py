"""Calibrating the energy score against ratings made by ear (ADR 0024)."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from curation_library import synthetic_tracks
from musicmatch.curator.calibration import RATING_COLUMNS, calibrate, read_ratings
from musicmatch.curator.energy import WEIGHTS
from musicmatch.curator.library import CuratorLibrary

ROOT = Path(__file__).resolve().parent.parent
OWNER_RATINGS = Path(__file__).resolve().parent / "energy_ratings.csv"


@pytest.fixture(scope="module")
def library():
    return CuratorLibrary(synthetic_tracks(500))


def spread(library, count=40):
    """Tracks from the calmest to the most energetic."""
    known = np.nonzero(~np.isnan(library.energy.score))[0]
    ranked = known[np.argsort(library.energy.score[known])]
    return [int(part[len(part) // 2]) for part in np.array_split(ranked, count)]


def ratings_by(library, measure, noise=0.0):
    """Ratings of a listener who hears only `measure`, with some disagreement."""
    chosen = spread(library)
    heard = np.nan_to_num(measure[chosen], nan=0.5) + np.random.default_rng(1).normal(0, noise, len(chosen))
    return {index: float(rating) for index, rating in zip(chosen, np.clip(np.round(1 + 4 * heard), 1, 5))}


def write_csv(path, library, ratings):
    lines = [",".join(RATING_COLUMNS)]
    for index, rating in ratings.items():
        t = library.tracks[index]
        cells = [t.lufs, t.loudness_range, t.bpm, t.density, t.brightness, t.fullness, int(rating)]
        lines.append(",".join("" if cell is None else f"{cell:g}" for cell in cells))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_a_listener_who_agrees_keeps_the_weights(library):
    result = calibrate(library, ratings_by(library, library.energy.score))
    assert result.agreement > 0.9 and not result.worth_changing and result.count == 40


def test_a_listener_who_hears_something_else_moves_the_weights(library):
    result = calibrate(library, ratings_by(library, library.energy.ranks["brightness"], noise=0.05))
    assert result.by_measurement["brightness"] > 0.9
    assert result.suggested["brightness"] > WEIGHTS["brightness"] + 0.2
    assert sum(result.suggested.values()) == pytest.approx(1, abs=0.01) and min(result.suggested.values()) >= 0
    assert result.worth_changing and result.suggested_agreement > result.agreement


def test_random_ratings_do_not_pretend_to_improve_anything(library):
    chosen = spread(library)
    worth = [calibrate(library, dict(zip(chosen, np.random.default_rng(s).integers(1, 6, 40)))).suggested_agreement
             for s in range(10)]
    assert np.mean(worth) < 0.15


def test_too_few_or_equal_ratings(library):
    chosen = spread(library)
    with pytest.raises(ValueError, match="too few"):
        calibrate(library, {i: 3 for i in chosen[:5]})
    with pytest.raises(ValueError, match="same rating"):
        calibrate(library, {i: 3 for i in chosen})


def test_the_weights_against_the_ratings_of_the_owner():
    """40 tracks of a real library rated by ear in December 2026 (ADR 0024). Whoever changes WEIGHTS or the
    way the score is built must not agree with them less than the weights they were checked with."""
    library, ratings = read_ratings(OWNER_RATINGS)
    result = calibrate(library, ratings)
    assert result.count == 40 and result.agreement >= 0.51
    assert not result.worth_changing  # the reason why the default weights were kept
    score = library.energy.score
    apart = [score[a] < score[b] for a in ratings for b in ratings if ratings[b] - ratings[a] >= 2]
    assert np.mean(apart) >= 0.8  # clearly different tracks are in the right order


def test_forty_anonymous_rows_tell_the_same_as_the_whole_library(library, tmp_path):
    ratings = ratings_by(library, library.energy.score, noise=0.1)
    rows, rated = read_ratings(write_csv(tmp_path / "r.csv", library, ratings))
    assert len(rows) == 40 and list(rated.values()) == list(ratings.values())
    assert calibrate(rows, rated).agreement == pytest.approx(calibrate(library, ratings).agreement, abs=0.05)


@pytest.mark.parametrize("line,complaint", [
    ("-10,5,100,3,1500,0.7,6", "Line 3: the rating"), ("-10,5,100,3,1500,0.7,", "Line 3: the rating"),
    ("-10,5,abc,3,1500,0.7,3", "Line 3: expected 7"), ("-10,5,100,3", "Line 3: expected 7"),
    ("-10,5,0,3,1500,0.7,3", "Line 3: the tempo"), ("-10,5,-90,3,1500,0.7,3", "Line 3: the tempo"),
])
def test_wrong_lines_are_named(tmp_path, line, complaint):
    path = tmp_path / "r.csv"
    path.write_text(",".join(RATING_COLUMNS) + "\n-12.5,5,,3,1500,0.7,2\n" + line, encoding="utf-8")
    with pytest.raises(ValueError, match=complaint):
        read_ratings(path)
    path.write_text("id,title\n1,2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="first line"):
        read_ratings(path)


def test_the_script_prints_the_verdict(library, tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("calibrate_energy", ROOT / "scripts" / "calibrate_energy.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    agree = write_csv(tmp_path / "agree.csv", library, ratings_by(library, library.energy.score))
    assert script.main([str(agree)]) == 0 and "Keep the current weights" in capsys.readouterr().out
    other = write_csv(tmp_path / "other.csv", library, ratings_by(library, library.energy.ranks["brightness"], 0.05))
    assert script.main([str(other)]) == 0 and "copy them into WEIGHTS" in capsys.readouterr().out
    assert script.main([str(tmp_path / "nothing.csv")]) == 1


def test_the_script_names_measurements_missing_from_the_csv(library, tmp_path, capsys):
    """Empty density and brightness cells are accepted by read_ratings, so the report must print them too."""
    spec = importlib.util.spec_from_file_location("calibrate_energy", ROOT / "scripts" / "calibrate_energy.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    path = write_csv(tmp_path / "r.csv", library, ratings_by(library, library.energy.score, noise=0.1))
    header, *rows = path.read_text(encoding="utf-8").splitlines()
    blank = [",".join("" if i in (3, 4) else cell for i, cell in enumerate(row.split(","))) for row in rows]
    path.write_text("\n".join([header, *blank]) + "\n", encoding="utf-8")
    assert script.main([str(path)]) == 0
    assert "no onset density, no brightness" in capsys.readouterr().out
