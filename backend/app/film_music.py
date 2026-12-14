import wave
from functools import lru_cache
from pathlib import Path

import numpy as np


RATE = 44100
BEAT = 0.5
TAU = 2 * np.pi
CHORDS = (
    (41, 57, 60, 64, 67), (43, 55, 59, 64, 65),
    (40, 55, 59, 62, 67), (45, 55, 58, 61, 64),
    (38, 53, 57, 60, 64), (43, 53, 59, 62, 64),
    (36, 52, 55, 59, 62), (36, 52, 57, 59, 62),
)
HOOK = (
    ((0, 76, .65), (.75, 79, .23), (1, 81, .9), (2.5, 79, .35), (3, 76, .68)),
    ((.5, 74, .35), (1, 76, .7), (1.75, 74, .2), (2, 71, 1.25), (3.5, 67, .33)),
    ((0, 71, .4), (.5, 74, .38), (1, 76, 1.2), (2.5, 79, .39), (3, 83, .63)),
    ((0, 82, .75), (1, 81, .45), (1.5, 79, 1.12), (3, 76, .45), (3.5, 73, .34)),
    ((0, 74, .9), (1.5, 77, .37), (2, 81, .69), (2.75, 79, .17), (3, 77, .61)),
    ((.5, 76, .42), (1, 74, 1.21), (2.5, 71, .3), (3, 74, .81)),
    ((0, 76, .72), (.75, 79, .25), (1, 83, 1.1), (2.5, 81, .35), (3, 79, .75)),
    ((0, 76, .67), (.75, 74, .22), (1, 72, 1.5), (3, 67, .41), (3.5, 71, .35)),
)


def _time(seconds):
    return np.arange(round(seconds * RATE), dtype=np.float32) / RATE


@lru_cache(maxsize=180)
def _voice(pitch, length, instrument):
    release = {'bass': .055, 'keys': .22, 'lead': .14, 'chime': .48, 'pad': .28, 'pluck': .055}[instrument]
    time = _time(length * BEAT + release)
    phase = TAU * (440 * 2 ** ((pitch - 69) / 12)) * time
    attack = .006
    if instrument == 'keys':
        wavelet = np.sin(phase + .78 * np.sin(phase * 2.001) * np.exp(-8 * time))
        wavelet += .28 * np.sin(phase * 1.003) + .16 * np.sin(phase * 4.01) * np.exp(-12 * time)
        wavelet *= np.exp(-2.2 * time)
    elif instrument == 'bass':
        phase += .43 * (1 - np.exp(-100 * time))
        wavelet = np.sin(phase) + .44 * np.sin(2 * phase) + .21 * np.sin(3 * phase) * np.exp(-6 * time)
        wavelet += .22 * np.sin(phase * 5) * np.exp(-27 * time)
        wavelet = np.tanh(wavelet * 1.36) * np.exp(-1.65 * time)
    elif instrument == 'lead':
        phase += .25 * np.sin(TAU * 5.4 * time) * np.minimum(1, time * 4) - .9 * (1 - np.exp(-55 * time))
        wavelet = np.sin(phase) + .22 * np.sin(2 * phase) + .12 * np.sin(3 * phase) * np.exp(-5 * time)
        wavelet += .28 * np.sin(phase * .997) + .10 * np.sin(phase * 4.002) * np.exp(-9 * time)
        wavelet *= .66 + .34 * np.exp(-6 * time)
        attack = .013
    elif instrument == 'pluck':
        wavelet = (np.sin(phase) + .68 * np.sin(2 * phase) + .4 * np.sin(phase * 3.006)) * np.exp(-17 * time)
        attack = .002
    elif instrument == 'pad':
        wavelet = np.sin(.997 * phase) + .84 * np.sin(phase * 1.002) + .37 * np.sin(phase * 2.006)
        attack = .19
    else:
        wavelet = (np.sin(phase) + .27 * np.sin(phase * 2.007) + .15 * np.sin(phase * 3.92)) * np.exp(-5 * time)
    envelope = np.minimum(1, time / attack) * np.clip((time[-1] - time) / release, 0, 1) ** 2
    return wavelet * envelope


def _drums(random):
    time = _time(.58)
    noise = random.standard_normal(len(time), dtype=np.float32)
    bright = np.diff(noise, prepend=np.float32(0))
    kick = np.sin(TAU * (49 * time + 2.2 * (1 - np.exp(-46 * time)))) * np.exp(-10 * time)
    kick += .20 * bright * np.exp(-290 * time)
    snare = np.sin(TAU * (175 * time + .8 * (1 - np.exp(-72 * time)))) * np.exp(-23 * time)
    snare += .54 * noise * np.exp(-16 * time) + .19 * bright * np.exp(-7 * time)
    clap = np.zeros_like(time)
    for offset in (0, .009, .021, .034):
        clap += noise * np.exp(-32 * np.maximum(0, time - offset)) * (time >= offset) * .26
    return dict(kick=kick, snare=snare, clap=clap, hat=bright * np.exp(-70 * time),
                open_hat=bright * np.exp(-17 * time), ride=bright * np.exp(-8 * time))


def compose(path: Path, beats: list[int]) -> None:
    if not beats or any(type(count) is not int or not 4 <= count <= 12 for count in beats):
        raise ValueError('每个镜头须为 4 至 12 个整拍')
    total = sum(beats)
    track = np.zeros((round(total * BEAT * RATE), 2), dtype=np.float32)
    random = np.random.default_rng(1952)
    drums = _drums(random)

    def mix(beat, sound, gain, pan=0):
        offset = round(beat * BEAT * RATE)
        target = track[offset:offset + len(sound)]
        target[:, 0] += sound[:len(target)] * (gain * (1 - pan))
        target[:, 1] += sound[:len(target)] * (gain * (1 + pan))

    def note(beat, pitch, length, voice, gain, pan=0):
        sound = _voice(pitch, length, voice)
        mix(beat, sound, gain, pan)
        if voice in ('lead', 'chime'):
            mix(beat + .75, sound, gain * .16, -.46)
            mix(beat + 1.5, sound, gain * .073, .52)

    final = total - 2
    for bar, start in enumerate(range(0, final, 4)):
        section = bar % 8
        chord = CHORDS[section]
        energetic = bar % 12 not in (0, 8, 9)
        for position in (0, 1.5, 2.75, 3.5):
            if start + position >= final:
                break
            for index, pitch in enumerate(chord[1:]):
                note(start + position + index * .006, pitch, 1.1 if position == 0 else .37,
                     'keys', .063 if position < 2 else .047, (index - 1.5) * .21)
        if bar >= 2:
            for index, pitch in enumerate(chord[1:]):
                note(start, pitch, min(final - start, 3.8), 'pad', .016, (-1) ** index * .56)
        for position, interval, length in ((0, 0, .74), (.75, 12, .21), (1.5, 7, .38), (2, 0, .48),
                                           (2.75, 12, .22), (3.5, 7, .32)):
            if start + position < final:
                note(start + position, chord[0] + interval, length, 'bass', .22 if interval == 0 else .143)
        for position, pitch, length in HOOK[section]:
            if start + position < final:
                note(start + position, pitch, min(length, final - start - position), 'lead', .123, .055)
                if energetic and position in (0, 1, 3):
                    note(start + position, pitch + 12, .38, 'chime', .036, .32)
        for step in range(4):
            beat = start + step
            if beat >= final:
                break
            if energetic or step in (0, 2):
                mix(beat, drums['kick'], .37 if step % 2 == 0 else .255)
            if step in (1, 3):
                mix(beat + .012, drums['snare'], .151)
                mix(beat + .026, drums['clap'], .142, -.18)
            mix(beat, drums['hat'], .024, .23)
            mix(beat + .517, drums['open_hat' if step == 3 else 'hat'], .046, -.28)
            if energetic:
                mix(beat + .78, drums['hat'], .018, .35)
                for pitch in chord[2:]:
                    note(beat + .51, pitch + 12, .17, 'pluck', .033, -.42)

    boundary = 0
    for index, count in enumerate(beats[:-1]):
        boundary += count
        style = index % 4
        time = _time(.64)
        noise = random.standard_normal(len(time), dtype=np.float32)
        wind = np.convolve(noise, np.ones(18 + style * 10, dtype=np.float32) / 8, mode='same')
        swell = np.sin(np.pi * time / .64) ** 3
        mix(boundary - .75, wind * swell, .101, .38 if index % 2 else -.38)
        mix(boundary, drums['ride'], .037, .33)
        if style == 0:
            for offset, pitch in enumerate(CHORDS[(boundary // 4) % 8][1:]):
                note(boundary - .375 + offset * .125, pitch + 12, .25, 'chime', .064, -.55 + offset * .35)
        elif style == 1:
            for step in range(4):
                mix(boundary - 1 + step * .25, drums['snare'], .055 + .02 * step, .42 - step * .28)
        elif style == 2:
            for offset, frequency in enumerate((276, 214, 161)):
                tone = np.sin(TAU * (frequency * time + 1.6 * (1 - np.exp(-43 * time))))
                mix(boundary - .75 + offset * .25, tone * np.exp(-14 * time), .123, -.4 + .4 * offset)
        else:
            mix(boundary - .5, drums['clap'], .18, -.33)
            mix(boundary - .25, drums['clap'], .18, .33)
            mix(boundary, drums['kick'], .105)

    mix(final, drums['kick'], .33)
    mix(final, drums['ride'], .052, -.16)
    note(final, 36, 1.4, 'bass', .22)
    for index, pitch in enumerate((52, 55, 59, 62, 67, 72)):
        note(final + .048 * index, pitch, 1.5, 'keys', .078, (index - 2.5) * .16)
    note(final + .24, 84, .74, 'chime', .079, .24)
    track[-round(RATE * .67):] *= np.linspace(1, 0, round(RATE * .67))[:, None]
    track[:256] *= np.linspace(0, 1, 256)[:, None]
    np.tanh(track * 1.4, out=track)
    track *= .71 / np.max(np.abs(track))
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((2, 2, RATE, 0, 'NONE', ''))
        audio.writeframes((track * 32767).astype('<i2').tobytes())
