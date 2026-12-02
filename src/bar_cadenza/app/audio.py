"""Sound (T042): the bar's music and room sound, looped in the background, and the effects.

Every sound is a record in assets/manifest.json. A scene plays one-shots by ID and names the
sounds that go on in its `sounding` set; those loop until they leave it. Music, room sound and
effects each have their own volume, kept in settings.json beside the saves. Without a sound
device, or a sound's file, the game goes on without it. Main thread only.
"""

import logging
from array import array
from pathlib import Path

import pygame
from pydantic import BaseModel, Field, ValidationError

from bar_cadenza.app.assets import Sound

log = logging.getLogger(__name__)

STEPS = 10  # a volume goes from 0 (off) to this
KINDS = ("music", "ambience", "sfx")
CHANNELS = 16
RETRIGGER_MS = 80  # the same effect again sooner is not played
FADE_IN_MS, FADE_OUT_MS = 40, 200  # a loop starts and stops without a click


class Volumes(BaseModel):
    music: int = Field(4, ge=0, le=STEPS)
    ambience: int = Field(6, ge=0, le=STEPS)
    sfx: int = Field(8, ge=0, le=STEPS)


class Audio:
    """Silent (`on` False) unless pygame's mixer has opened a device."""

    def __init__(self, root: Path, sounds: list[Sound], settings: Path) -> None:
        self.settings = settings
        try:
            self.volumes = Volumes.model_validate_json(settings.read_bytes())
        except OSError, ValidationError:
            self.volumes = Volumes()
        self._sounds: dict[str, tuple[Sound, pygame.mixer.Sound]] = {}
        self._loops: dict[str, pygame.mixer.Channel] = {}
        self._played: dict[str, int] = {}
        self._music: Sound | None = None
        self.on = pygame.mixer.get_init() is not None
        if not self.on:
            log.warning("no sound device: playing without sound")
            return
        pygame.mixer.set_num_channels(CHANNELS)
        for sound in sounds:
            try:
                if sound.kind == "music":  # streamed: minutes long
                    pygame.mixer.music.load(root / sound.file)
                    self._music = sound
                else:
                    self._sounds[sound.sound_id] = sound, _load(root / sound.file, sound.gain)
            except (OSError, pygame.error) as exc:
                log.warning("%s: cannot load assets/%s (%s)", sound.sound_id, sound.file, exc)
        self._apply()
        if self._music:
            pygame.mixer.music.play(-1)
        for sound, loaded in self._sounds.values():
            if sound.kind == "ambience":
                loaded.play(-1)

    def play(self, sound_id: str) -> None:
        """Once; nothing if it started less than RETRIGGER_MS ago."""
        now, last = pygame.time.get_ticks(), self._played.get(sound_id, -RETRIGGER_MS)
        if sound_id in self._sounds and now - last >= RETRIGGER_MS:
            self._played[sound_id] = now
            self._sounds[sound_id][1].play()

    def loop(self, sounding: set[str]) -> None:
        """Keep exactly these going: each starts once, and fades out when no longer named."""
        for sound_id in self._loops.keys() - sounding:
            self._loops.pop(sound_id).fadeout(FADE_OUT_MS)
        for sound_id in sounding - self._loops.keys():
            if sound_id in self._sounds:
                channel = self._sounds[sound_id][1].play(-1, fade_ms=FADE_IN_MS)
                if channel is not None:  # None: every channel is busy
                    self._loops[sound_id] = channel

    def set_volume(self, kind: str, value: int) -> None:
        """Heard at once and kept; if it cannot be written, it lasts for this session."""
        value = min(max(value, 0), STEPS)
        if value == getattr(self.volumes, kind):
            return
        self.volumes = self.volumes.model_copy(update={kind: value})
        self._apply()
        text = self.volumes.model_dump_json(indent=1)
        try:
            self.settings.write_text(text, encoding="utf-8", newline="\n")
        except OSError as exc:
            log.warning("cannot save the settings: %s", exc)

    def _apply(self) -> None:
        if not self.on:
            return
        # Squared, so the steps sound even.
        level = {k: (getattr(self.volumes, k) / STEPS) ** 2 for k in KINDS}
        if self._music:
            pygame.mixer.music.set_volume(level["music"] * self._music.gain)
        for sound, loaded in self._sounds.values():
            loaded.set_volume(level[sound.kind])


def _load(path: Path, gain: float) -> pygame.mixer.Sound:
    """The file at `gain` × its recorded level (the mixer alone cannot raise it)."""
    sound = pygame.mixer.Sound(path)
    if gain == 1:
        return sound
    samples = array("h", sound.get_raw())  # the mixer's format: 16-bit signed
    loud = array("h", [min(max(round(x * gain), -32768), 32767) for x in samples])
    return pygame.mixer.Sound(buffer=loud)
