# Classroom voice commands

The examples below are teacher utterances. Put a registered student's name or alias before the instruction, or address the student at the end (for example, “Tumayo ka, Ethan”). “Everyone, please sit down” targets the class. A physical command without a student or class address has no individual target.

| Intent | English | Filipino | Taglish | Response |
| --- | --- | --- | --- | --- |
| Stand | Stand up / please stand / get up | Tumayo ka nga / pakitayo / paki tumayo | Mag-stand up ka / stand ka muna | `STAND` with the usual individual acknowledgment |
| Sit | Sit down / take a seat / have a seat | Umupo ka / maupo ka na / pakiumupo | Sit down ka na / mag-sit ka | `SIT` with the usual individual acknowledgment |
| Raise hand | Raise your hand / put your hand up | Itaas mo ang kamay mo / magtaas ka ng kamay / taas kamay | Raise hand ka | Silent `RAISE_HAND` for the addressee |
| Lower hand | Lower your hand / hands down / put your hand down | Ibaba mo ang kamay mo / ibagsak ang kamay | Lower hand ka na | Silent `LOWER_HAND` for the addressee |
| Answer | Answer the question | Sagutin mo ang tanong / ikaw ang sumagot | Ikaw na ang mag-answer | Spoken response through the usual playback path. The last classroom question supplies context. |
| Stop talking | Stop talking / stop speaking | Tumigil ka muna sa pagsasalita | Stop ka muna | Silent `STOP_TALKING` in the backend response. See client limitation below. |
| Invite volunteers | Who wants to answer? / Any volunteers? | Sino ang gustong sumagot? / Sino ang may gustong sumagot? / Sino ang gustong magtaas ng kamay? | Who wants sumagot? / Sino ang gustong mag-answer? | The class volunteer selector can return zero or more silent hand raises. Selecting a student, a new invitation, or a timeout can lower waiting hands. |
| Call, greet or introduce | Ethan! / Hello / Introduce yourself | Kumusta / Magpakilala ka | Ethan, please magpakilala ka | Name alone produces acknowledgment. Greetings and introductions request speech. |
| Ask an academic question | Explain / name / list / compare / calculate / solve | Ano / bakit / paano / ipaliwanag / ihambing / tukuyin | Can you explain kung bakit …? | Spoken answer within the selected curriculum. Supported students may prepare with silent `THINKING` or give a spoken `IDK`. |

**Recognition and routing.** `StudentRegistry.resolve_with_status` resolves aliases. `MicrophoneCommandRouter._targets` checks whether the student was addressed. `classify_teacher_input` recognizes the directive and its speech intent. Punctuation, hyphens and capitalization are normalized for matching. A combined directive such as “Stand up and explain photosynthesis” can request posture and speech together. “What does stand up mean?” requests speech only.

**State and playback.** `StudentRegistry.apply_direct_action` tracks the last commanded posture per student and session. Repeating the same posture produces a silent `NONE` even after an intervening conversation. This tracks backend dispatch, without an acknowledgment from the headset that an animation played. Normal answers use `speak=true` with `NONE` or a supported academic action. Playback drives talking. Name-only calls do not stand the student up.

**Language.** `infer_response_language` sets the response language from the utterance or an explicit direction such as “Answer in English,” “Sumagot ka sa Tagalog,” or “Explain it in Taglish.” Subject, grade, strand, persona and voice still come from the session and student registry. Language inference is heuristic.

**Client limitation.** The saved BP_XRPawn graph export shows STAND, SIT, TALK, RAISE_HAND, LOWER_HAND, THINKING and IDK switch cases. It has no explicit STOP_TALKING case. A StopTalking function in a student asset by itself does not establish that the pawn dispatches this command. The existing microphone pause during student playback also limits when a spoken stop request can be heard. In-headset interruption remains unverified.
