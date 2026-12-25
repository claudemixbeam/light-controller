# Find lights

Approved in conversation on 2026-12-25.

## Why

Setting up a venue or lights with no manual: work out where each light is (its
DMX address and its place on stage) and what each channel does. DMX is one way,
so the app moves channels and the person taps what they saw.

## What it does (Stage tab > Find)

1. **Find**: brings up blocks of unused channels, asks "Did anything light up?",
   and halves the block until it reaches one light.
2. **Identify**: moves one channel at a time; tap Dimmer, Red, Pan, Shutter,
   Nothing and so on. Any channel can be picked again; Back undoes an answer.
3. **Place**: click where the light hangs on the stage.
4. **Reuse**: saves the result as a new light type, then tries the following
   addresses for identical lights and asks about each one.

## Rules

- Refuses to start during a show; a show that starts ends the search.
- Never drives channels of patched lights, protected channels, channel copies,
  desk faders that are up, or channels listed under "Never touch".
- Values move gently (full range in 0.6 s). Stop, Blackout, closing the page and
  ten minutes without an answer all put every channel back to 0.
- An unknown reset or lamp channel cannot be recognised before it is tried. The
  panel says so, and that lights may flash.

## Approaches

1. **The person watches (picked).** Any light, no extra gear, a few taps each.
2. Webcam: nearly automatic, but needs a dark room and a fixed camera, and is
   unreliable on gobo, prism, focus and speed. Could answer the same questions later.
3. RDM: needs a capable adapter and lights, and does not work through QLC+.

## How the search works

Many lights show nothing until several channels are up (dimmer and red). Plain
halving loses those, so it halves a *range*: the shortest run from the start of
the block that lights up gives the last channel needed, then the shortest run
ending there gives the first. Both ends are then known to matter, so that run is
kept up while the channels after it and before it are tried. Blocks overlap by
half, so a light across a block edge is still found.

## Limits

- Universes 1-4, one at a time. Types are saved in `config/light_types.json`
  (git-ignored, part of show transfer). `config/fixtures/` stays read-only.
- Two channels with the same job (pixel bars): only the first is used.
