# `ciris-harness server`: CIRISServer's own scenarios

Real `ciris-server` nodes on one machine, driven over their own HTTP API: claim, contacts, chats, room files, calls,
a person's second device, restarts, link flaps, a roll to a new build. No Docker and no test build: every node is the
binary you name.

```sh
ciris-harness server chat --binary ~/.cache/ciris-server-under-test --work DIR     # one scenario
ciris-harness server all --binary B --work DIR                                     # one pair through seven basic stages
ciris-harness server list --binary B --work DIR                                    # the full list, in lanes
ciris-harness server roll --binary OLD --roll-to NEW --work DIR                    # the roll rehearsal
ciris-harness server peer up --binary B --work DIR --name "Ada Test"               # one node for a real phone or desktop
ciris-harness server topologies                                                    # the built-in topologies
ciris-harness server down --work DIR                                               # stop a mesh left by --keep
ciris-harness server --help                                                        # every scenario and option
```

Exit code 0 is PASS (or SKIPPED: read the report). The record is `DIR/report.json`; each node's log is
`DIR/<node>/node.log`. Through a run spec it is a suite of `format: native`
([`examples/server/native.yaml`](../examples/server/native.yaml)).

- **Run a copy of the binary.** A later build replaces `target/debug/ciris-server` under a running mesh.
- **No node leaves the mesh.** Every node is started with an explicit `--bootstrap`. The exceptions are
  `peer --production-mesh` and `python3 -m ciris_harness.server.prod_churn`, which join the production mesh: run them
  only when that is what you want.
- **Ports** come from 4600 to 4799. `HARNESS_PORT_LO` and `HARNESS_PORT_HI` give a run a band of its own.
- **A known-red step** names its issue and does not fail the run. `--include-known-red` runs it.
- **`--mint-key-ids`** gives every node a key label minted for the run and names it on every command that opens
  the node's home. Without it a node takes the server's default label, which on a machine with a real install is that
  install's: use the option there. A topology with an AI in a home is refused with it, by name. On macOS a node
  keeps a wrapper key in the login keychain under its label, and nothing removes a minted one after the run.

## The scenarios

"List" marks the ones `ciris-harness server list` runs. The others run by name. A test holds this page to the code:
every scenario, topology and setting must be here.

### First run, owner and trust

| scenario | list | what it proves |
|---|---|---|
| `claim` | yes | A node is claimed over the console claim, first run ends, and it names its owner. |
| `claim_portable` | yes | A node is claimed with a portable key folder read in place. The folder is made by `ciris-server identity create --portable` where the server has it (0.7.4), and the claim leaves it as it was. |
| `fed_claim_link` | yes | A node claimed at federation scope is held by the node it dials. |
| `owner_accepts_roots` | yes | The owner's acceptance of each trust root is written once, kept over a restart, and withdrawn by the un-trust. |
| `owner_after_a_day` | | A person signed in with Google before the node had an owner, joined by code, and their session ran out: every way back in works. |
| `registry_refusals` | yes | The build registry's routes on a node with no pipeline grant: each wrong request is refused by name. |
| `traces` | yes | The trace routes answer the owner only. |
| `age` | yes | An adult who says so reads back as one, and the lowest band a person stated wins. |
| `two_holders` | | Two accord holders sign one pipeline grant, each on their own node; every row reaches every node. |
| `later_root_seat`, `later_root_dialler` | | A second trust-root bundle is imported on the canonical, or on a person's node. Older nodes must not receive it, must restart with their mesh up, and must still chat. |
| `later_root_recover` | | An older node that takes the second bundle restarts with no mesh; the new build (`CIRIS_HARNESS_ROLL_TO`) starts on its store with nothing lost. `--binary` must be an older build, on persist up to 62.10.0. |

`two_holders` and `later_root_*` run on a throwaway trust root and need `CIRIS_HARNESS_CEREMONY_TOOL`.

### Contacts

| scenario | list | what it proves |
|---|---|---|
| `contact` | yes | Contacts by a person's code, by a node's code and by ID. |
| `contact_request`, `contact_request_by_id` | yes | One person adds the other, by code or by ID alone; the other sees the request and accepts it; then they chat. |
| `contact_request_away` | yes | The other person's node is off when it is added. The canonical holds the request until it returns. |
| `contact_request_unannounced` | yes | The same between two people who never announced themselves. |
| `contact_request_file` | yes | The request, the chat and a room file, each person linked only to the canonical. |
| `codes` | yes | Contact codes are the only link: no node is told of another. The link comes back after a restart. |
| `codes_hidden_chat` | yes | Two people behind the canonical, neither announced, give each other their codes and chat. |
| `direct_after_accept`, `direct_after_accept_by_id`, `direct_after_accept_unannounced` | yes | A direct link forms only after the contact was accepted, never before. |
| `names` | yes | A name a person gives themselves is read by the other; a name the reader gives stays on the reader's node. |

### Rooms and messages

| scenario | list | what it proves |
|---|---|---|
| `chat` | yes | A pair room, a message each way. |
| `codes3` | yes | A private room of three, linked by codes alone; every message opens on the other two. |
| `leave` | yes | A person who left is told so, at once and for good. |
| `seat_gap`, `seat_gap_codes` | yes | Accept and type at once: the message is held and sent, never lost. |
| `invite_restart` | yes | The founder's node is killed after inviting. The person invited is still seated once it is back. |
| `link_flap` | yes | One node's link is cut for 10 to 45 s, four times. Every message arrives after the link returns. |
| `withdraw_devices` | | A message written on one of a person's devices and withdrawn on the other reads withdrawn on every node. |
| `withdraw_own_copy` | | After a person withdraws a message and files, their own devices keep their copy and the other person's node holds none. FAILS on persist up to 62.10.0. |

### Files and disk space

| scenario | list | what it proves |
|---|---|---|
| `room_file`, `codes_file` | yes | A room file is written on one node and pulled by the other. |
| `files_unopened` | | Two files nobody opens reach every node, and the writer holds one receipt per stored object from each. Can FAIL on CIRISEdge 47.4.4, where a 3 MB file often does not arrive. |
| `file_unopened_alone` | | The same with one file and nothing else in the room. |
| `files_unopened_roll` | | Receipts missing from before an upgrade are signed after it. Needs `CIRIS_HARNESS_ROLL_TO`. |
| `file_to_both_devices` | | Two files from the other person reach, and open on, both devices of a person who has two. FAILS on CIRISEdge 47.4.4 (one run). |
| `disk_full` | | A node at its own disk cap refuses a file by name, keeps its messages going, starts again, and takes files again once there is room. Needs ciris-server 0.7.2. A disk that is really full is not tested. |

### A person's other devices

| scenario | list | what it proves |
|---|---|---|
| `add_device` | yes | A new device joins by the add-device code alone. |
| `add_device_hidden_owner` | | The same when the owner's first node gives out no address to dial. |
| `add_device_chat`, `add_device_away` | yes | A device that joins gets the chats that were there; also when the other person's node is off. |
| `add_device_later_rooms`, `add_device_later_chat` | yes | Rooms and chats made after the join reach the new device. |
| `add_device_later_invite`, `add_device_pending_invite` | yes | An invitation sent after the join, or one that was waiting during it, reaches the new device. |
| `add_device_then_contact`, `add_device_then_invite` | yes | A contact made after the join; the chat is opened by the contact, or by the new device. |
| `remove_device` | | A person removes a device: it leaves their list and opens nothing written afterwards. FAILS on ciris-server 0.7.1 and earlier, which have no route for it. |

### Homes with and without an AI

| scenario | list | what it proves |
|---|---|---|
| `fold`, `fold_announce` | | A node started the way CIRISAgent 3.0 starts it: chat and a call; announcing right after the claim. |
| `home_gains_ai`, `home_loses_ai`, `home_set_up_without_ai` | | A home stays the same node, with its owner, contact and chat, when an AI is added or it is started without one. On ciris-server 0.7.1 the first two FAIL and the third passes. |
| `home_switched_before`, `home_switched_before_plain`, `home_lost_ai_before` | | A home that an older build split gets its owner's node back on the new one. Need `CIRIS_HARNESS_ROLL_TO` and `CIRIS_HARNESS_ROLL_TO_FOLD_PYTHON`. |

All of these need `--fold-python`, a Python that has the `ciris_server` wheel of the same build as `--binary`. Without
one, a scenario whose home starts with an AI is SKIPPED, by name; `home_gains_ai` and `home_switched_before*` try the
Python that runs the harness.

### Calls

| scenario | list | what it proves |
|---|---|---|
| `call` | yes | A rings, B answers, a video frame crosses; then a ring that is declined. |
| `call3` | yes | A call of three: everyone hears everyone. |
| `call_again`, `call_restart` | yes | Calling again soon after a call ended; a call before and after a restart. |
| `call_both`, `call_both_seat` | yes | Both press call in the same second and end in one call, linked by code or through the canonical. |
| `share` | yes | A screen share's start and end reach the other person. |
| `relay_cost` | yes | What a call costs a canonical that relays it, in bytes. |
| `call_rejoin`, `call_rejoin_joined`, `call_rejoin_other`, `call_rejoin3` | | A person leaves a live call and presses call again: one call, not two. By the opener, by one who joined without hearing the ring, by the other member, and in a room of three. |
| `call_split_ring`, `call_split_decline` | | A person who declined presses call later and lands in the call that is going on. |
| `call_split_ring_bob_first` | | The same when they learn of the call from someone they were never introduced to. |
| `call_leave_stays_gone` | | A person who left a call of three is not listed again. |
| `call_introducer_leaves` | | The member both others were introduced to leaves; the two who stay still hear each other. |
| `call_again_talks` | | A call, both hang up, and 3 s later a new call in the same room: both hear each other within 10 s, three times. FAILS on CIRISEdge 47.4.4 (#1148). |
| `call_scale` | | A measurement, with no bar beyond the call being held: one call per cell (`HARNESS_SCALE_CELLS`), every member sending a real H.264 clip and an Opus track. Prints a table: what arrived and could be decoded, late frames, freezes, and the CPU and memory of each node. Linux only; needs ffmpeg and a video file (`HARNESS_SCALE_SOURCE`). |
| `call_classroom` | | A measurement toward a target: a teacher and a class, every one of them sending (the teacher `360p`, a student `thumb`), up a ladder of class sizes to 50 students or to what a call holds (`HARNESS_SCALE_MOST`). What counts is the students the teacher sees and the students who see the teacher; each student asks the other students for their lowest layer (`audio_only` on `call/layers`), and `video_beside` says what of the students' pictures reached each other all the same. A member whose node was never let into the call is listed in `not_in` and counted as not seen. Prints `TARGET` with how many students the teacher saw. Linux only; needs ffmpeg and `HARNESS_SCALE_SOURCE`. |
| `call_livestream` | | A measurement toward a target: one phone films, one ordinary member is in the room beside it, and viewers watch, up a ladder to 100 viewers or to what a call holds. The phone and the viewers join as a phone's app does (`relay: false`); the member beside them joins as a desktop does and is the only one who can pass the picture on. Give the phone a narrow line with `HARNESS_SCALE_UPLINK_KBIT=first:<kbit>`, or it sends to every viewer itself. `by_role` says what the phone, the member beside it and a viewer each sent, received and fed. Prints `TARGET` with how many viewers saw the phone. Linux only. |
| `call_part` | | One machine's PART of a call measured on several machines (`HARNESS_PARTS`, `HARNESS_PART`): its share of the members, one room and one call with the other parts', which meet on the production mesh (`HARNESS_PARTS_REACH=canonical`) or on a meeting point of the run's own (`HARNESS_PARTS_BOOTSTRAP`), and talk through the run's mailbox (`HARNESS_RENDEZVOUS`). Linux, macOS and Windows. Each part records its half under `<work>/parts/`; `ciris-harness server call_parts_merge --records DIR` prints what `call_scale` prints, over every part's. The cells are `call_scale`'s, shapes included. See [Across machines](#a-call-measured-on-several-machines). |
| `both_press_again` | yes | After a call, both press call at once, three times: the two nodes land in one call each time, and each hears the other on the socket of the call its node is in (CIRISServer#1036). |
| `stale_socket` | | Both press call at once; the socket of the call that gave way publishes into no call and is ended by the node, and a new socket carries media both ways (CIRISServer#1036). Needs ciris-server 0.7.4. |
| `call_second_device` | | A ring reaches both devices of a person; one answers, the other stops ringing and then joins the same call. Everyone hears everyone, and the person counts as one member. Needs ciris-server 0.7.2. |
| `call_own_second_device` | | A person opens a call on one device and joins it on their other one, which did not ring. Needs ciris-server 0.7.2. |
| `call_decline_one_device` | | A ring declined on one device ends on the person's other one, and the caller hears one decline. Needs ciris-server 0.7.2. |
| `call_ring_no_route` | | A ring sent while the other person's link is cut is heard once it is back. |
| `call_mixed` | | Calls between two builds. Needs `CIRIS_HARNESS_MIX_BINARY`. |

### What a node tells a client about a call

A client does not poll for a call: it listens. These hold a node to the words a client is written against, on its
event stream (`GET /v1/calls/events`), its room list and the call socket. Two people, a pair room, no media and no
client. For a consumer's own clients in a call, see [call-matrix.md](call-matrix.md).

| scenario | list | what it proves |
|---|---|---|
| `call_ring_answered` | | A ring comes on the other person's event stream naming the caller's call; the answer ends it `answered`; each call socket says `leg_up` for the other's node. |
| `call_ring_declined` | | A decline ends the ring `declined` on the stream of the person who declined. |
| `call_ring_cancelled` | | The caller leaves before an answer: the ring ends `cancelled`. |
| `call_ring_timeout` | | Nobody answers: the ring ends `timeout`, and the caller's socket says the call ended `no_answer`. |
| `call_join_live` | | A call opened with no ring is listed as live on the other node and named on its stream; it does not ring; pressing call joins that call; after both leave, the stream says it is over. |
| `call_live_minute` | | 70 s into a call that goes on: what the other node's list and stream say of it, and that pressing call still joins it. A node that no longer lists it is CIRISServer#1019, a known red. |
| `call_link_drops` | | One node's process is stopped and continued: the other's call socket says `leg_down`, cause `link_closed`, and `leg_up` again once it is back. |
| `call_contract` | | All seven on one pair, in about three and a half minutes. Then what cannot be made here is skipped by name: a link replaced (CIRISHarness#67), a call in a second room, a person's second device in the call (that one is `call_second_device` and its two neighbours above). |
| `pair_room` | | No call: two people linked by contact code and a room between them, and nothing else. With `--keep` it is the pair another tool runs against; `ciris-harness call-matrix` starts it. |

### Continuous call media

These put a steady stream on every caller's socket (audio 50 frames a second, video 30) and report delivery, the share
on time, latency, freezes, and the gap when something happens in the room. A steady call must deliver 99 %, 99 % on
time, with no freeze. At an event the numbers are recorded, and the step fails only above a wide ceiling. A call of
three is audio only, as on the server. None is in the list.

| scenario | what happens during the call |
|---|---|
| `stream_pair`, `stream3` | Nothing: a steady call of two, and of three. |
| `stream_join` | The room's third member joins. |
| `stream_leave`, `stream_remove` | One of three leaves the room, or is removed. What still reaches them is counted. |
| `stream_invite` | A new person is invited to the room and accepts. |
| `stream_device` | One caller adds a second device. |
| `stream_restart` | One node stops and starts, and its person joins again. |
| `stream_again` | Both hang up and call again 3, 8 and 15 s later. |
| `stream_both` | One member leaves as another invites someone. |
| `stream_matrix` | `stream_pair` and `stream_join` over a grid of upload limits, loss and delay. |

### The wire layer

Every node's links go through a forwarder the harness owns ([below](#the-wire-layer-and-the-passive-observer)). None
is in the list.

| scenario | what it proves |
|---|---|
| `wire_view` | Every node-to-node byte is on the wires, by the kernel's own counters, and a burst of messages shows on them. |
| `wire_impair` | With one upload limited to 250 kbit/s and 100 ms, a 200 KB file and messages still arrive, and the limit holds. |
| `wire_call` | Where a call's bytes go: through the canonical or over a direct path. |
| `wire_shaped` | With shaping on in every home, how the records on each link are sized. It reports; it does not judge. |

### A canonical under load, and upgrades

| scenario | list | what it proves |
|---|---|---|
| `seat_churn` | | Many throwaway nodes come and go (`--churn`, `--churn-wave`), then two fresh people use the canonical: what that costs it. |
| `seat_peer_memory` | yes | The memory a canonical still holds for nodes that are gone. See [seat-peer-memory.md](seat-peer-memory.md). |
| `roll_further_key` | yes | A mesh with a person's second device, rolled from an older build. Needs `CIRIS_HARNESS_ROLL_TO`. |
| `all` | | One pair of people through claim, contact, chat, file, call and traces. |
| `accord_drill_device` | | A drill signed on a holder's own device is taken, shows in every node's history, and a replay or a wrong signature is refused by name. |
| `accord_later_root` | | A later trust root: proposed and signed by two holders on one node, in force there, and handed to nobody (it travels by release). |
| `adc_count` | | Every node's device-list counters, as they stand, with how the read went. |
| `add_device_after_restart` | | A device joins by the code after its node was restarted. |
| `add_device_counted` | | The built-in add-device stage; whatever its end, every node's request, pairing and link counters are recorded. |
| `add_device_deny_after_second_join` | | The owner's deny is answered after the joining node asked a second time. |
| `add_device_restart_mid_join` | | The joining node restarts in the middle of the join, and still ends up seated. |
| `add_device_retry_after_deny` | | A join denied once can be asked for again. |
| `add_device_retry_after_owner_deny` | | After the owner denied it, the same device asks again and is let in. |
| `add_device_rooms_mailbox_whole` | | After `add_device`: the owner founds rooms, the joined device takes its key in each, and no node's mailbox cut the ids it answers for. |
| `add_refusals` | | CIRISServer#1072: an invitee's read of the room answers 403 chat.not_a_member; a second add of a seated member answers 409 community.already_member |
| `block_peer` | | A and B share a chat of two and, with C, a room of three. A blocks B: the refusal is written, the chat of two is left, the room of three is not. While it stands B's new message, ring, re-invitation, invitation to a new room and contact request do not reach A, and B's message in the room of three does. A unblocks: no room is rejoined; B invites A to a new room and it arrives, A accepts, and B's mes |
| `both_press_again_077` | | after a call (the opener leaves first), both press call within milliseconds, six rounds: no socket refused after a 200 join, no join naming a call the node left, both in one call, each hears the other on a socket of that call |
| `c077_accept_while_first_away` | | CIRISServer#1020 point 4: a contact accepted on a second device while the first device is offline |
| `c077_contact_offline_device` | | CIRISServer#1086/#1040: a second device and a contact offline when it starts |
| `c077_remove_contact` | | CIRISServer#956: removing a contact ends its rows and its direct link; adding it again restores both |
| `c077_remove_on_joined_device` | | CIRISServer#956: a removal signed by a device that joined by code (first device away) ends the contact at the contact within a minute and on the first device; added again on the joined device, all three list each other |
| `c077_remove_then_readd` | | CIRISServer#956 both ways: removed on the first device, added again on the second, listed again on the first; removed again, back on neither |
| `connect_blocked` | | Bob blocked Alice: to her the request looks delivered; his owner reads that it came and why it is not shown; nothing of it is in her answers or her log |
| `connect_caller_leaves` | | Alice's app asks to open a chat and goes away at once; the invitation still arrives under her id; each side's log tells its half; a second press joins |
| `connect_from_old` | | an honest person on an OLDER server adds somebody on this one: is the invitation proven to be theirs, and how soon; also when their add was lost, and once the receiver adds them. The binary is a script that starts the old program for `bob` (`OLD_NODES`, `OLD_BIN`, `NEW_BIN`, `MIXED_LOG`) |
| `connect_from_old_updated` | | the same person updates to this server while the invitation waits, and one accepts by hand before that |
| `connect_inviter_away` | | Bob says yes while Alice's node is down: the mail node keeps his answer, and he is let in after her node is back |
| `connect_key_late` | | Alice asks for Bob before any serve node holds a key of his; the request stays open, says why, and goes by itself once he announced; he accepts |
| `connect_restart_midway` | | the same, with Alice's node killed while it looks: the same request goes on after the start |
| `contact_count` | | Every node's device-list counters, as they stand, with how the read went. |
| `first_after_restart` | | the first message after either side's restart, and two sent at once, timed, with what every mesh counter of both nodes moved by (CIRISEdge#1211) |
| `first_after_restart_far` | | the same with `CIRIS_HARNESS_DELAY_MS` on every hop (set `CIRIS_DIRECT_LINK_FACILITATOR=off`, or the direct path goes round it) |
| `first_after_restart_full` | | the same when both stores hold `CIRIS_HARNESS_MADE_ROWS` too, as a device in use does |
| `first_after_restart_hidden` | | the same between two nodes that cannot dial each other |
| `first_after_restart_long_chat` | | the same in a chat that holds `CIRIS_HARNESS_PREFILL` messages: the wait must not grow with the chat (CIRISEdge#1213) |
| `flags2` | | a moderator's flag hides a message from both sides of a chat at once, the reader may look, and the flag's end shows it again |
| `flags3` | | the same in a room of three; a member who is no moderator can flag and hides nothing |
| `leave_call` | | pair chat in a live call; B leaves the room: the call ends on B's node; A reads B gone |
| `leave_cut_off` | | pair chat on wires; every link of B's node is cut; B leaves (200 at once, gone locally) while A still reads two; the links return and A reads B gone; A invites B again |
| `leave_decline` | | A invites B; B declines: gone from the inbox, no room; A asks again: not shown (until block, CIRISServer#1035) |
| `leave_device` | | the person's second device (add-device code) leaves the chat; the first device follows; the other person reads them gone and invites them back |
| `leave_device_first_off` | | The person's first device is OFF while their second device leaves the chat. Back on, with an owner session, it stops listing the room. |
| `leave_others_offline` | | pair chat; A's node is stopped; B leaves (200 at once, gone locally); A's node comes back and reads B gone; A invites B again |
| `leave_pair` | | pair chat by codes; B leaves; A reads one member and turns the keys; A opens the chat again: B holds a new invitation and comes back by accepting |
| `leave_room3` | | room of three by codes; B leaves: 200 at once, gone from B's list, community.left; A and C read two members and B's key off the roster; A's next message is under a new epoch; A invites B again: a new invitation, no room until B accepts; B is back under a new key |
| `leave_seating` | | A invites B; B accepts and leaves at once while the seat is confirmed: 200, never community.seating; A ends with B not seated; invited again, B comes back |
| `leave_self_room` | | a leave of the person's own notes room answers 200 own_notes and changes nothing |
| `messages_through_the_move` | | a message each way every second while a new link moves from the canonical to a direct path; the reader restarts before each round |
| `registry_all_serve` | | three serve nodes seated under a throwaway trust root; a build registered on any node stands, files included, on all three (CIRISServer#1074; needs `CIRIS_HARNESS_CEREMONY_TOOL`, `CIRIS_BUILD_SIGN_BIN`) |
| `removed_asks_again` | | after B removed A: what A still lists, that the chat they share works, and what B sees when A asks again (CIRISServer#1098) |
| `reset_alone` | | Start over on a node with no link: unclaimed at once and after a restart, and it can be claimed again |
| `reset_alone_announced` | | the same for a node that had announced itself |
| `reset_keeps_contacts_elsewhere` | | Round 5 (CIRISServer#1092): Start over of ONE of alice's devices is not alice removing her contacts. After she claims it again as herself, her other device still lists bob, past the 2-minute window in which an end that may be half of a reset is held back, and can still message him. |
| `reset_stays_unclaimed` | | Start over with a serve node in reach: nothing that node holds gives the device back to its former owner |
| `room3_accept_together` | | two people accept into one room within seconds; the second needs the first one's yes, is let in by it, and then all three read each other |
| `seats_converge` | | what one serve node holds alone (a history put into its store) reaches the other two once all three are seats, nobody pressing anything. `CIRIS_HARNESS_MADE_ROWS`: the rows; `CIRIS_HARNESS_FILL_S`: the bound; with `CIRIS_HARNESS_ROLL_TO` all three are updated on the way |
| `self_manifest` | | a node started from the installed wheel and one from the binary each check their own files after their start, name their target, claim no pass with nothing registered, and check again on ?refresh=true |
| `three_shape` | | Every node's device-list counters, as they stand, with how the read went. |

`roll` is a command of its own: it replaces the nodes one at a time, the canonical first, and checks identity, session,
chat and a call after each.

## The full list

`ciris-harness server list` runs 48 scenarios, the ones CIRISServer checks a release with: 45 in lanes, two at a time
(`--lanes`, up to 4), then the three that measure rates, memory or CPU one at a time. `--only a,b` and `--skip c`
choose, and only from those 47: a scenario with no "yes" above runs by its own name. `--wrap "CMD"` puts a command
before each scenario, such as a build box's scheduler.

`DIR/summary.txt` gets a line as each scenario ends; `DIR/report.json` is one native report, its failures
named `<scenario>/<step>`. Two lanes share ports 4600-4799, the range a native suite has anyway; the third and fourth
take 5300-5499 and 5500-5699. Without `CIRIS_HARNESS_ROLL_TO` the roll scenario rolls the build to itself.

Run as a suite, a list that is BROKEN by one scenario still names the scenarios that FAILED: the mesh job's line
says both, and its summary lists every scenario that is not a pass with its first failing step
([mesh-job.md](mesh-job.md)).

## Topologies

`--topology` takes one of these names, or a JSON or YAML file of the same shape.

| topology | nodes |
|---|---|
| `pair` | A canonical and two people; bob also dials alice. |
| `pair-via-canonical` | The same, and the two reach each other only through the canonical. |
| `pair-hidden-via-canonical` | The same, and neither gives out an address to dial, as behind a NAT. |
| `pair-hidden-droppable` | The same, and bob's link can be cut. |
| `pair-two-canonicals` | Two canonicals and two people. |
| `pair-direct` | Two people, no canonical; bob dials alice. |
| `pair-far` | A canonical and two people who reach each other only through it, each connection through a wire that can delay it. |
| `old-and-two`, `old-and-four` | A canonical, bob, who runs an older server, and two or four people beside him (`connect_from_old*`). |
| `pair-codes-only`, `trio-codes-only`, `quad-codes-only` | Two, three or four people whose only link is a contact code. |
| `scale-codes-only` | As many people as the largest call `call_scale` is asked for, linked by contact codes only. |
| `scale-part` | The members `HARNESS_PARTS` gives this machine's part (`HARNESS_PART`), named `p00`, `p01`, ... across the parts in order. |
| `scale-classroom`, `scale-livestream` | As many people as the largest step of `call_classroom`'s or `call_livestream`'s ladder, every pair linked by contact codes. |
| `pair-plus-device` | Two people and an unclaimed device. |
| `new-device`, `new-device-hidden-owner` | One person and an unclaimed device; the second also has a canonical and an owner who gives out no address. |
| `dial-fresh` | An unclaimed device that dials a person's node. |
| `seat-pair` | A canonical and two people who start late. |
| `fold-pair`, `fold-pair-via-canonical`, `fold-codes-only` | Pairs in which one or both homes have an AI. |
| `wired-pair-hidden`, `wired-trio-hidden` | A canonical and two or three people, every link a wire. |

A node may set:

| key | meaning |
|---|---|
| `canonical` | Booted first; every other node bootstraps to it. |
| `claim` | Whether the harness claims it. |
| `dial` | Other nodes it dials. |
| `hidden` | It gives out no address. |
| `late` | It starts when the scenario says so. |
| `fold` | It is started the way CIRISAgent 3.0 starts it. |
| `droppable` | Its link can be cut. |
| `wired` | Its links are wires. |
| `alone` | alice |
| `c077-hidden-pair-plus-device` | canonical, alice, bob, phone |

## A call measured on several machines

One machine measures a call of about eight people honestly; past that it is the machine that is measured
(`call_scale`, and CIRISHarness#117). `call_part` runs a share of the people on each of several machines, and the
shares are one room and one call:

```sh
# on each machine, with its own HARNESS_PART (0, 1, 2) and --work:
HARNESS_PARTS=6,4,4 HARNESS_PART=0 HARNESS_RENDEZVOUS='{"artifacts": "<run>-<attempt>"}' \
  HARNESS_PARTS_REACH=canonical HARNESS_SCALE_CELLS=4:360p HARNESS_SCALE_CLIPS=clips \
  ciris-harness server call_part --binary ciris-server --work w0 --mint-key-ids
# afterwards, over every machine's --work:
ciris-harness server call_parts_merge --records DIR
```

- **The parts must be able to dial one node.** A GitHub runner takes no inbound connection, so on runners that node
  is the production canonical (`HARNESS_PARTS_REACH=canonical`): the nodes start as a shipped install starts, each
  with an identity that expires, and the Bridge session is told the run's size first. A measuring build
  (`test-anchor`, with `CIRIS_TEST_CALL_PEOPLE`) may join it too: the owner's ruling of 2027-01-02. Such a build still
  goes to no package index and into nobody's real home. Machines that can reach each other (one machine, one network)
  can meet on a node of the run's own instead (`HARNESS_PARTS_BOOTSTRAP`).
- **The parts talk through the run's mailbox** ([cross-runner.md](cross-runner.md)): the run's own artifacts on
  GitHub, a directory on one machine. Few, large messages: who each part's members are, the room, how many members
  each node reads, each call's times, and that a part's half is recorded.
- **Part 0 leads.** It holds the founder, invites each member in turn and waits until every node of every part reads
  the room one larger; each part accepts and voices for its own members. It then plans each call: when each member
  presses, when the media starts and stops. A member whose node is in no call 40 s after its press presses again.
- **Each machine's clock is its own.** The presses and the media are at times of day, so the machines need the time
  right to about a second, and a latency between two machines has the difference of their clocks in it. What arrived,
  what could be decoded and what froze do not depend on the clocks.
- **The clips are the same files on every part**: a picture is checked against its sender's clip, and two ffmpegs
  do not encode alike. Make them once (`av_clip.make`) and hand them to every part in `HARNESS_SCALE_CLIPS`.
- **Direct, or through another node.** The canonical introduces the nodes; the media is meant to go direct. Each row
  has `links`: every node's legs by where the other end is (`same_machine`, `other_machine`) and whether the leg is
  direct (`call/numbers` says `Neighbour`) or goes `through_another` node, with the kbit/s each kind carried. The
  table's last column is the direct legs between machines, of all the legs between machines.
- **The report** (`call_parts_merge --records DIR --report FOLDER`): see [What a call looked like](#what-a-call-looked-like).
- **What a node cost** is read on Linux, macOS and Windows (a process's CPU time); the busiest thread and the
  machine's own load are Linux's.

`.github/workflows/call-scale.yml` runs this from `measure/call-scale.json`: a run with `parts` gets a job for each
part on the runner it names, and a last job that merges.

## What a call looked like

`call_scale`, `call_classroom`, `call_livestream` and `call_parts_merge --report` write a report a person can read:
`report.html` (opens by itself, light and dark), one `.svg` a picture, `report.md` (GitHub's summary, where a call of up
to twelve people is drawn) and `mesh.json` (the facts under them). `call_scale` and its shapes write it in
`<work>/report/`. For each call it has:

- **Sentences**, most important first: whether everybody heard and saw everybody, how many links between machines were
  direct, what share of the traffic went through another node, the busiest direction, who passed a stream on.
- **The mesh as a picture.** People on a circle, grouped by machine. A line is as thick at each end as what leaves that
  end. Blue is direct, green the same machine or network, dashed orange through another node. Pointing at a line says
  what it carried each way and its round trip.
- **Every link as a table**, the busiest first, with what reached each side.

A run on several machines also has the mesh the devices formed before any call, from the nodes' own logs: which pairs got
a direct link and in how many seconds, or why not. Before it stands how the room filled: one column a person with the
seconds it took to let them in, and, when not everybody got in, whether the run's time was up or somebody did not arrive.

**What is measured, and what is not.** A link's path is the node's own word on every version. What a link carried is
measured only where the node serves `call/numbers`; elsewhere the thickness is the media that arrived from that person,
the least the link can have carried, and the report says so under the picture. Who passed a stream on is worked out: the
stream arrived, its own link carried too little for it, and exactly one other link into that viewer carried enough. Where
several could have, nobody is named.

## Settings

Options are in `ciris-harness server --help`. The rest are environment variables:

| variable | for |
|---|---|
| `CIRIS_HARNESS_ROLL_TO` | The new build, for a scenario that upgrades nodes while it runs. |
| `CIRIS_HARNESS_ROLL_TO_FOLD_PYTHON` | A Python with the new build's wheel, for `home_switched_before`, `home_switched_before_plain` and `home_lost_ai_before`. |
| `CIRIS_HARNESS_MIX_BINARY` | The other build, for `call_mixed`. |
| `CIRIS_HARNESS_CEREMONY_TOOL` | CIRISServer's `genesis-ceremony` binary, for `two_holders` and `later_root_*`. |
| `CIRIS_HARNESS_MADE_ROWS` | `seats_converge`: a sqlite file of made-up strangers' rows (`ceg_statements`, `ceg_row_names`, `federation_keys` of a store). Never copy `ceg_changes`: the store's triggers write it. |
| `CIRIS_HARNESS_FILL_S` | `seats_converge`: seconds the other serve nodes have to hold them all (1200). |
| `CIRIS_HARNESS_PREFILL`, `CIRIS_HARNESS_DELAY_MS` | `first_after_restart_long_chat`, `_far`: messages the chat holds (500), and the delay one way on each hop (20). |
| `CIRIS_HARNESS_FILL_WHO`, `CIRIS_HARNESS_SETTLE_S` | `first_after_restart_full`: whose store is filled (`both`, or a node's name), and the seconds before it is measured (60). |
| `CIRIS_HARNESS_GAP_S` | `room3_accept_together`: seconds between the two acceptances, a round for each (`0,2`). |
| `CIRIS_HARNESS_TIMES`, `CIRIS_HARNESS_FIRST_S` | `first_after_restart*`: rounds (8), and the seconds a message may take (15). |
| `HARNESS_FOLD_PYTHON`, `HARNESS_AGENT_DIR` | The same as `--fold-python` and `--agent-dir` (a CIRISAgent checkout whose adapter the fold uses; without it a stub answers). |
| `HARNESS_FOLD_AGENT_KEY` | `0` starts a fold without an agent key of its own. |
| `CIRIS_HARNESS_SERVER_SCENARIOS` | The same as `--scenarios`, separated like `PATH`. |
| `HARNESS_PORT_LO`, `HARNESS_PORT_HI` | The port band. |
| `HARNESS_STREAM_SECS` | Seconds of steady media in `stream_*` (60). |
| `HARNESS_MATRIX_SECS`, `HARNESS_MATRIX_CELLS` | `stream_matrix`: seconds per cell (15), and only the first n cells. |
| `HARNESS_CALL_SETTLE_S` | `stream_matrix`: the wait between two calls (16). |
| `HARNESS_WIRE_SHAPING` | `wire_shaped`: the shaping choice written to each home (`offering`). |
| `HARNESS_INMSG_BYTES`, `HARNESS_BIG_FILE_BYTES` | `room_file`: the size of the file sent in a message (12,000) and of the big one (3,000,000). |
| `HARNESS_CODES_ALLOW_BOOTSTRAP` | `1` lets the code scenarios run on nodes that also dial each other. |
| `HARNESS_PROBE_SELF_INVITE` | `1` adds a diagnostic probe to the later-device scenarios. |
| `CIRIS_HARNESS_SEAT_WRAP` | A command put before each canonical, such as a profiler. |
| `CIRIS_HARNESS_SEAT_TOOLS` | Read-only diagnostic scripts run against the canonical in `seat_peer_memory`. |
| `CIRIS_HARNESS_CHURN_HOLDINGS` | A folder for what each throwaway node held before it was killed. |
| `CIRIS_HARNESS_CONTACT_HOLD_S` | seconds a removed or kept contact is watched (`c077_*`) |
| `CIRIS_HARNESS_DEVICE_ROOMS` | rooms the person has before a device is added (`add_device_rooms_mailbox_whole`) |
| `CIRIS_HARNESS_RESET_HOLD_S` | seconds a reset node must stay unclaimed (`reset_stays_unclaimed`; 130) |
| `HARNESS_SCALE_CELLS` | `call_scale`: the calls, in order, as `<people>:<profile>[:<senders>]` (`2:360p,3:360p,4:360p`); the profiles are in `server/av_clip.py`. A cell can also be a shape: `class:<students>[:<teacher's profile>[:<students' profile>]]` or `live:<viewers>[:<profile>]`. `call_classroom` and `call_livestream` take it in place of their ladders. |
| `HARNESS_SCALE_VIDEO_PEOPLE` | `call_scale`: what every member says when it joins: its app does video with up to so many people (`video_people`). Unset, nothing is said, and a node holds video to two people. |
| `HARNESS_SCALE_UPLINK_KBIT` | `call_scale`: what a node sends to other nodes leaves through a line of this many kbit/s: `600` for every node, `first:1500` for the first alone (the teacher, the phone), `first:1500,rest:20000` for both (Linux; `sudo -n` for a cgroup, a packet mark and an htb class per node on `lo`, and those nodes are started again inside their cgroups). Unset, a node's uplink on one machine has no end and every sender sends to everybody itself. |
| `HARNESS_SCALE_MOST` | `call_classroom`, `call_livestream`: the most people a call holds (16); their ladders stop there. |
| `HARNESS_PARTS` | `call_part`: how many members each part holds, in order (`6,4,4`). |
| `HARNESS_PART` | `call_part`: which part this machine is (0 holds the founder and leads). |
| `HARNESS_PARTS_REACH` | `call_part`: `canonical` starts the nodes as a shipped install starts, on the production mesh, each with an identity that expires. A measuring build may join it too (the owner, 2027-01-02). Tell the Bridge session the run's size before the first run. |
| `HARNESS_PARTS_BOOTSTRAP` | `call_part`: `host:port[,...]`, a meeting point of the run's own that every part can dial, in place of the production mesh. |
| `HARNESS_PARTS_FORWARDERS` | `call_part`: with `HARNESS_PARTS_BOOTSTRAP`, the node key(s) of that meeting point, which carry the parts' sealed mail. |
| `HARNESS_PARTS_RUN` | `call_part`: the name the parts' messages are filed under in the mailbox (`scale`). |
| `HARNESS_PARTS_MINUTES` | `call_part`: how long the mesh is held once every part said hello (45, at most 60). A node's identity expires that long after it starts, plus the wait and a margin. |
| `HARNESS_PARTS_WAIT` | `call_part`: seconds a part waits for the other parts to come up (2700). |
| `HARNESS_SCALE_PACE` | `call_part`: seconds between one member's press of call and the next (6). |
| `HARNESS_SCALE_CODES` | `call_scale`: `all` has every pair exchange contact codes, so every two nodes have a link of their own. Otherwise a star around the founder. |
| `HARNESS_SCALE_SOURCE`, `HARNESS_SCALE_CLIPS` | `call_scale`: the video file the profiles are encoded from, or a folder of clips already encoded. |
| `HARNESS_SCALE_SECS`, `HARNESS_SCALE_WARM`, `HARNESS_SCALE_SETTLE`, `HARNESS_SCALE_IDLE` | `call_scale`: seconds measured in each call (15), before measuring (4), for everybody to be let in (40), and of the same nodes with no call (0). |
| `HARNESS_SCALE_TOGETHER`, `HARNESS_SCALE_PACED` | `call_scale`: `1` has everyone press call in the same instant; or join one at a time, this many seconds after everyone in the call is connected. |
| `HARNESS_SCALE_NODES`, `HARNESS_SCALE_ROOM`, `HARNESS_SCALE_QUEUE` | `call_scale`: how many nodes start, how many of them the room begins with, and a file of cells that is read as it grows. |

## A peer for a real device

`ciris-harness server peer` keeps one node running on this machine's LAN address, so a phone or a desktop app can add
it as a contact, chat with it and be checked against a given server build:

```sh
ciris-harness server peer up     --binary B --work DIR --name "Ada Test"
ciris-harness server peer code   --work DIR                        # its contact code, for the device to add
ciris-harness server peer add    --work DIR --code CODE_OR_KEY_ID
ciris-harness server peer chat   --work DIR --with PERSON_KEY_ID
ciris-harness server peer accept --work DIR [--room ROOM]
ciris-harness server peer say    --work DIR --room ROOM --text "hello"
ciris-harness server peer name   --work DIR --name "New Name"
ciris-harness server peer status --work DIR
ciris-harness server peer down   --work DIR
```

It dials nobody unless `--production-mesh` is passed, which puts a throwaway identity on the production mesh.

## Adding a scenario

A scenario is a topology and a list of stages. Put a module in `ciris_harness/server/ext/` with any of `STAGES`,
`SCENARIOS`, `PLANS` and `TOPOLOGIES`; it is found by name. Import by full name
(`from ciris_harness.server.scenarios import Ctx`), and add it to the tables above. A stage may stop a node, change it
and start it again on the same home: `node.binary`, `node.fold`, and `node.key_id` (passed to the server as `--key-id`).
A stage that reads a node's event stream uses `ciris_harness.server.call_events.EventStream`.

A scenario that does not belong here yet can stay in a folder of its own, as `<name>_scenarios.py`. A name the package
already has is refused.

```sh
ciris-harness server mine --scenarios ~/my-scenarios --binary B --work DIR
```

## The wire layer and the passive observer

A node marked `wired` in a topology dials through a forwarder that logs every send to `DIR/wire.jsonl` and can limit
its rate, delay it, add jitter, lose packets, or drop the link. It needs no root. It models two NATs of the easiest
kind (full cone). It does not model a symmetric NAT, so a direct link here does not show that one forms on a real
network; for that, run a dial across two runners ([cross-runner.md](cross-runner.md), `nat: {claim: direct}`). A wired
mesh cannot be left running with `--keep`: its wires live in the harness process.

In a stage, `ctx.mesh.wires["bob"]` lists that node's wires:

```python
w = ctx.mesh.wires["bob"][0]
w.impair(rate_kbit=250, delay_ms=100, jitter_ms=20, loss=0.02, loss_burst=4)
w.clear()
w.drop(hold=20)
```

The passive-observer (GPA) analysis reads that log and asks what someone who sees every link could learn: whether load
shows through cover traffic, whether flows can be matched, whether relay choice is uniform. All of it is in
[server-gpa.md](server-gpa.md). It needs `pip install 'ciris-harness[gpa]'`.

**It has judged synthetic traces only, never a real mesh.** Two parts are missing: no scenario writes the ground truth
it compares with (`DIR/truth.jsonl`), and none calls its `gpa_report` stage.
