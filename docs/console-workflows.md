# Lighting console workflow comparison

This review compares documented operator workflows across seven products.
It does not measure market share or hardware performance. The priorities
are based on the risks of operating a show from a laptop with one screen.

| Workflow | Market evidence | Decision for Light Controller |
| --- | --- | --- |
| Programming to recorded music | [ChamSys MagicQ timeline](https://docs.chamsys.co.uk/magicq/_exports/magicq.pdf#page=247) combines audio, timeline navigation and markers. Its [cue stacks](https://docs.chamsys.co.uk/magicq/1.9.8.x/manual/cue_stacks.html) also support manually advanced playback. | Keep an optional local reference waveform beside the ruler. Give spoken or improvised events a separate GO stack. |
| Following another operator | [Avolites Titan timelines](https://manual.avolites.com/docs/timelines/) let the operator disconnect from an external clock for editing. | Make following timecode explicit. Require local playback first and show whether valid timecode is arriving. |
| Reusing fixture settings | [grandMA3 presets](https://help.malighting.com/grandMA3/2.0/HTML/presets.html) distinguish attribute groups and fixture scope. | Capture only selected fixture channels in a palette. Keep the Look as a base so changing colour leaves position alone. |
| Touchscreen operation | [ONYX playback controls](https://support.obsidiancontrol.com/Content/Onyx_Manual/Playback/Playback_Controls.htm) provide on-screen playback controls alongside hardware controls. | Use large pads with visible state and expose the same GO action through MIDI Learn. |
| Organizing a personal console | [ETC Eos Magic Sheets](https://www.etcconnect.com/WebDocs/Controls/EosFamilyOnlineHelp/en/Content/18_Magic_Sheets/About_Magic_Sheets.htm) provide direct access to custom layouts. | Save section and pad order per show on each computer. Keep Blackout and Close in a fixed header. |
| Exclusive playback | [QLC+ Solo Frames](https://docs.qlcplus.org/v4/virtual-console/solo-frame) group controls for mutually exclusive playback. | Explain playback takeover beside the pads. Keep group release distinct from stopping the timeline. |
| Unscripted music | [SoundSwitch Autoloops](https://support.soundswitch.com/en/support/solutions/articles/69000847100-soundswitch-autoloops-explained) use beat-aligned fallback playback. | Keep beat-synced Chasers accessible during performance. Leave the transition under operator control when a timeline ends or external timecode disappears. |

## Rehearsal checks

* Open two clients. Move a mixer level in one, then edit a clip from the
  other. Check the level and hidden state after reopening.
* Use a known track with visible transients. Compare the waveform, markers,
  monitored sound and light output at the beginning and end. Check latency
  on the actual audio interface and DMX path.
* Disconnect timecode during playback and verify internal playback continues.
  Stop the show and confirm that incoming timecode cannot restart it.
* Rehearse a missing Look and an empty Chaser, mute a track, release a group,
  and exercise Blackout from Perform. Test the intended USB or network
  output before opening the venue.
