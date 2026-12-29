# The Second Receipt — sound effects

Ten unique files cover the twelve `AUDIO RECEIVED:` placeholders in the bundled quests. Both endings share the Seraph acceptance and Liwei shutter cues. The quests currently work with ship AI narration in place of the sounds.

Give each cue a sense of where it came from. Radio is narrow and slightly rough; machinery is close and physical; the bar sounds like a room you’re actually standing in. Use EAX-style reverb for the physical spaces if useful and bake it into the WAV. Muffle a weak transmission or damaged recording, not the character’s voice in every scene. Keep spoken lines separate for TTS.

| # | Cue | What makes the sound | Effects and space |
|---|---|---|---|
| 1 | Rook’s hatch recording | A loose cargo-hatch latch strikes the frame twice. After a pause, the hatch drags along its track. | Narrow mono radio playback, mild compression, and a little static at the edges. Keep the two strikes and scrape recognizable through the filter. |
| 2 | Lab telemetry | Tavi’s recorder plays three samples of the hybrid relic’s response in quick succession, then Tavi presses Stop. | Three short, dry electronic pulses with a faint low vibration underneath. End with a close mechanical button click and a clean cutoff. |
| 3 | Merope interception | The receiver locks onto two overlapping flight-clearance channels. Both are using the same dead pilot’s call sign. | A short squelch burst, then two narrow radio layers that briefly overlap. Give one a little flutter and the other a clipped cutoff. Leave the call-sign dialogue to TTS. |
| 4 | Unidentified caller | An unknown transmitter takes over the comms channel. The other traffic cuts out before the caller speaks. | One sharp tone over the existing radio noise, then a sudden drop to silence. End the clip there so the caller’s TTS enters on a dead channel. |
| 5 | Hauler archive | The buried recorder plays the original hatch recording, including the part Rook’s copy cut off. | Use the same hatch recording and timing as #1, with less radio filtering. Let the scrape die into a little recorder hiss; leave room for “Leave the ramp down” to enter separately. |
| 6 | Azimuth confirmation | A research terminal stamps the commander’s predicted death as confirmed before the AI finishes reading it. | A clean, dry two-note confirmation chime, closer to a successful checkout than an alarm. The unsettling part is how routine it sounds. |
| 7 | Holt’s testimony dropout | A damaged recording loses Holt’s voice, exposing a Thargoid structure’s pulse underneath. | Abrupt voice-band dropout, then a low resonant pulse with a faint rough overtone. No big glitch or impact. Leave a clean edge for Holt’s TTS to return. |
| 8 | Coalsack manifest | Tavi aligns the two survey recordings. Their pulses lock together, then Seraph’s receipt tones arrive before the manifest. | Start with two offset versions of #7. Bring them together into one stronger pulse, then interrupt it with a short series of dry receipt tones. |
| 9 | Seraph’s acceptance | Seraph plays an automatic confirmation, repeats it, and gets no clearance back. | Reuse the receipt tone from #8, isolated. Play it twice with an uncomfortable gap, then leave silence. Keep any spoken confirmation separate. |
| 10 | Liwei bar shutter | The bartender bumps the shutter against its stops twice, then pulls it down along its rails. | Match the rhythm of #1 and #5, but use lighter knocks, a longer rolling scrape, and a short, warm room reflection. No radio filter. |

For the recurring motif, start the knocks at **0.00 s** and **0.22 s**, with the scrape starting around **0.85 s**. Use that timing in all three scenes. At Liwei, the player should recognize the rhythm before realizing it’s just the bartender closing up.
