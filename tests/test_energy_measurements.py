"""The measurements behind the energy score: density, brightness, fullness, start and end (ADR 0024)."""

import numpy as np
import pytest

from audio_synth import SR, silence, sine, synth_song, write_wav
from musicmatch.domain.tempo import alternative_tempos, catalog_tempo_is_tag, tempo_fit
from musicmatch.dsp.energy import curve_fullness, estimate_brightness, estimate_onset_density
from musicmatch.dsp.loudness import LoudnessMeter
from musicmatch.dsp.tempo import estimate_tempo
from musicmatch.services.analyzer import AudioAnalyzer
from musicmatch.services.audio_decoder import AudioDecoder


def clicks(per_second: float, seconds: float = 20.0) -> np.ndarray:
    signal = np.zeros(int(SR * seconds))
    for n in range(int(per_second * seconds)):
        start = round(n / per_second * SR)
        click = np.hanning(400)[: signal.size - start]
        signal[start:start + click.size] += click
    return signal


@pytest.mark.parametrize("per_second", [1.5, 3.0, 6.0])
def test_density_counts_the_onsets_per_second(per_second):
    assert estimate_onset_density(clicks(per_second), SR) == pytest.approx(per_second, abs=0.15)


def test_density_does_not_depend_on_the_mastering_level():
    song = synth_song(seconds=20, bpm=100, seed=3)
    assert estimate_onset_density(song * 0.05, SR) == pytest.approx(estimate_onset_density(song, SR), abs=0.1)


def test_music_without_attacks_has_zero_density_and_no_audio_has_none():
    t = np.arange(SR * 12) / SR
    pad = sum(np.sin(2 * np.pi * f * t) for f in (220.0, 277.2, 329.6)) / 3
    assert estimate_onset_density(pad, SR) == 0.0
    assert estimate_onset_density(silence(12), SR) is None
    assert estimate_onset_density(clicks(3.0, seconds=4), SR) is None  # too short to tell


def test_brightness_is_the_centre_of_the_spectrum_at_any_level():
    assert estimate_brightness(sine(1000, 4, -12), SR) == pytest.approx(1000, abs=25)
    assert estimate_brightness(sine(3000, 4, -40), SR) == pytest.approx(3000, abs=40)
    both = sine(1000, 4, -12) + sine(3000, 4, -12)
    assert estimate_brightness(both, SR) == pytest.approx(2000, abs=50)
    assert estimate_brightness(silence(4), SR) is None


def test_brightness_ignores_the_treble_that_low_bitrates_cut():
    song = sine(1000, 4, -12)
    assert estimate_brightness(song + sine(12000, 4, -12), SR) == pytest.approx(estimate_brightness(song, SR), abs=25)


def test_fullness_of_the_loudness_curve():
    assert curve_fullness([0.5] * 100) == 1.0
    assert curve_fullness([0.05] * 90 + [0.5] * 10) == pytest.approx(0.19, abs=0.01)
    assert curve_fullness([0.0] * 10) is None and curve_fullness([]) is None


def edges(signal):
    meter = LoudnessMeter(SR, 1)
    meter.feed(signal)
    return meter.edge_loudness()


def test_start_and_end_loudness_follow_the_track():
    start, end = edges(np.concatenate([sine(1000, 20, -30), sine(1000, 20, -12)]))
    assert end - start == pytest.approx(18.0, abs=0.2)


def test_silence_and_fade_outs_are_not_the_end_of_a_track():
    body = sine(1000, 30, -12)
    plain = edges(body)
    padded = edges(np.concatenate([silence(5), body, silence(8)]))
    assert padded == pytest.approx(plain, abs=0.2)
    fade = sine(1000, 10, -12) * 10 ** (-np.linspace(0, 60, SR * 10) / 20)
    assert edges(np.concatenate([body, fade]))[1] == pytest.approx(plain[1], abs=1.5)


def test_edges_of_silence_and_of_very_short_audio():
    assert edges(silence(5)) == (None, None)
    assert edges(sine(1000, 0.2, -12)) == (None, None)
    start, end = edges(sine(1000, 2, -12))  # shorter than the 15 s window
    assert start == pytest.approx(end, abs=0.1)


def test_the_analyzer_fills_every_energy_measurement_in_its_single_pass(tmp_path):
    opened = []

    class CountingDecoder(AudioDecoder):
        def open(self, *args, **kwargs):
            opened.append(args[0])
            return super().open(*args, **kwargs)

    path = write_wav(tmp_path / "song.wav", synth_song(seconds=20, bpm=100, seed=2))
    features = AudioAnalyzer(CountingDecoder(ffmpeg_path=None, use_miniaudio=False)).analyze_file(str(path))
    assert len(opened) == 1
    assert features.onset_density > 1 and 200 < features.brightness_hz < 5500
    assert 0 < features.curve_fullness <= 1
    assert features.start_lufs == pytest.approx(features.integrated_lufs, abs=3)
    assert features.end_lufs == pytest.approx(features.integrated_lufs, abs=3)


# ----------------------------------------------------------------------
# Tempo doubts
# ----------------------------------------------------------------------


def reading(bpm):
    song = synth_song(seconds=40, bpm=bpm, seed=1)
    tempo = estimate_tempo(song, SR)
    return tempo, alternative_tempos(tempo.bpm, tempo.confidence, estimate_onset_density(song, SR))


def test_a_fast_track_read_at_half_tempo_is_doubtful_however_confident():
    right, no_doubt = reading(90.0)
    assert right.bpm == pytest.approx(90, abs=0.5) and no_doubt == ()
    wrong, alternatives = reading(180.0)
    assert wrong.bpm == pytest.approx(90, abs=0.5) and wrong.confidence > right.confidence  # why density is used
    assert alternatives == (pytest.approx(180, abs=1),)
    assert tempo_fit(right.bpm, no_doubt, 85, 110) == "SURE"
    assert tempo_fit(wrong.bpm, alternatives, 85, 110) == "DOUBTFUL"


def test_alternative_tempos():
    assert alternative_tempos(100, 0.9, 3.3) == ()  # two onsets per beat
    assert alternative_tempos(100, 0.9, 5.0) == (200,)
    assert alternative_tempos(140, 0.9, 2.4) == (70,)  # hardly one onset per beat
    assert alternative_tempos(100, 0.1, 3.3) == (50, 200)  # low confidence: either way
    assert alternative_tempos(100, 0.9, None) == ()


def test_tempo_fit_considers_the_alternatives():
    assert tempo_fit(190, (95,), 90, 110) == "DOUBTFUL"  # half of it fits
    assert tempo_fit(190, (), 90, 110) is None
    assert tempo_fit(90, (), 90, 110) == tempo_fit(110, (), 90, 110) == "SURE"  # limits included
    assert tempo_fit(90, (180,), 80, 200) == "SURE"  # right whichever it is
    assert tempo_fit(None, (), 90, 110) is None


def test_catalog_tempo_source():
    assert catalog_tempo_is_tag(98, "tag") and catalog_tempo_is_tag(98, None)
    assert not catalog_tempo_is_tag(120, None)  # the placeholder
    assert not catalog_tempo_is_tag(98, "dsp") and not catalog_tempo_is_tag(120, "default")
