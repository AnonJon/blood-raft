# raft

[![BloodPkg](https://bloodpkg.org/badge/anonjon/blood-raft.svg)](https://bloodpkg.org/pkg/anonjon/blood-raft/)

[Raft](https://raft.github.io) for [Blood](https://blood-lang.org): several servers keep the same list
of entries, as long as more than half of them are up and can talk to each other.

The group elects a leader. You propose entries to it, and it copies them to the others. An entry is
committed once more than half of the servers have it on disk. From then on it isn't lost, and every
server gets the same entries in the same order.

Servers can be added and removed while the group runs.

**This is unfinished, so don't trust it with data you need.** So far only the demo below has been built
on it.

There are two packages, and the demo:

- `raft` does the thinking. It's pure Blood with no capabilities: it does no I/O and has no clock.
- `raft.disk` keeps what a server has to remember in a folder, so that it survives a crash or a power
  cut. You can also bring your own storage.
- `raft.demo` is a small database made with both, in [`demo`](demo).

You bring the network and the timer. Tested with Blood 0.0.19 and 0.0.20 on Linux (Intel/AMD and
ARM), and with 0.0.19 and 0.0.24 on macOS (Apple silicon).

## Install

```sh
blood pkg add github:AnonJon/blood-raft@v0.2.0 --path core --name raft
blood pkg add github:AnonJon/blood-raft@v0.2.0 --path disk --name raft.disk --caps Fs
```

Leave out the second one if you bring your own storage.

All servers in a group should run the same version. Until 1.0, a new one may change the messages or the
files, and then can't work with the old.

## Try it

This runs three servers on your computer, which talk to each other over
[yamux](https://github.com/AnonJon/blood-yamux). Build it in a copy of this repository:

```sh
git clone https://github.com/AnonJon/blood-raft && cd blood-raft
blood build raft.demo.main --release -o raft-demo
```

If Blood says that `package.lock` is for another version, run `blood pkg update` first. Then start each
server in its own terminal:

```sh
./raft-demo serve 1
./raft-demo serve 2
./raft-demo serve 3
```

In a fourth one, use them:

```sh
./raft-demo set name Ada
./raft-demo get name
./raft-demo status
./raft-demo count
```

`count` adds 1 to a number again and again. While it runs, stop any one server with Ctrl-C or `kill -9`.
If that was the leader, there's a pause of about a second until the others have a new one, and then it
goes on without skipping or repeating a number. Start the server again and it catches up. With two
servers stopped, nothing gets an answer until one is back.

You can also replace a server while `count` runs. Start a new one, add it, and take an old one out:

```sh
./raft-demo serve 4 --at 127.0.0.1:7104
```

```sh
./raft-demo add-server 4 127.0.0.1:7104
./raft-demo remove-server 1
./raft-demo status
```

`add-server` returns once the new one has everything and has a vote. Server 1 says when it isn't needed
anymore, unless it was down when that happened. A number can't be used again, so the next one is 5.

To run it on three computers, start each with the same
`--servers 10.0.0.1:7101,10.0.0.2:7101,10.0.0.3:7101`. The other commands need `--servers` too, but one
address that's up is enough. It has no passwords or encryption, so only do that on a network where you
trust everyone.

- **Many changes share one save.** On an Apple silicon Mac, all three servers on the same disk, one
  client gets 76 changes a second when it waits for each, and 1,900 when it asks for 60 at once.
- **Reads go through the list of entries too,** so they're never out of date, but take as long as a
  change.
- **If a change gets no answer, the client asks again** with the same id, and the servers don't make it
  twice. If it gives up after ten seconds, the change may still be made later.
- **All data is held in memory,** and a value can be about 1 MB.

[`demo/server.blood`](demo/server.blood) shows how to put the parts together, and
[`demo/members.blood`](demo/members.blood) how to add and remove servers.

## How it works

Each server opens its folder and runs a `Node`:

```blood
let (disk, saved) = raft.disk.Disk.open("data", 1)?
defer raft.disk.Disk.close(move disk)
let node = raft.Node.new(raft.Config { id: 1, members: raft.voters([1, 2, 3]) }, move saved)?
```

Give all servers that begin a group the same `members`. That's only used the first time: from then on,
who is in the group is on disk.

Tick it at a steady pace, hand it the messages that arrive, propose entries to it if it leads, and then
do what it asks:

```blood
/// Call this after every `tick` and `receive`, and after proposing.
fn act(mut node: raft.Node, mut disk: raft.disk.Disk) needs { std.sys.Fs } fails { raft.disk.Error } {
    while node.to_save() is .Some(new) {
        disk.save(new)?
        node.saved(new)
    }
    for m in node.take_messages() { send(m) }
    for c in node.take_committed() {
        match c {
            .Entry { data, .. } => apply(data),
            .Members { members, .. } => connect_to(members),
            .Snapshot { data, .. } => start_over(data),
        }
    }
    if node.wants_snapshot() { node.snapshot(everything()) }
}
```

`send`, `apply`, `connect_to`, `start_over` and `everything` are yours to write.

`Message.to_bytes` and `Message.from_bytes` turn messages into bytes for the network and back.

Propose an entry with `propose`, which tells you who leads if this server doesn't:

```blood
let place = node.propose(move data)?
```

It's committed when `take_committed` returns an entry with the same `place`. If it returns one with the
same `index` and another `term`, yours was lost and you can propose it again.

A snapshot keeps the list from growing forever. It's whatever you need to rebuild what you made from the
entries so far, as bytes, and it takes their place. You get it back after a restart. A server that was
away for too long gets another server's, and then has to throw away what it had.

`node.role()`, `node.term()`, `node.leader()` and `node.members()` say how things stand.

## Adding and removing servers

The leader changes who is in the group, one server at a time:

```blood
let place = node.change(.Add { id: 4, about: move address })?
```

1. **Start the new server** with an empty folder and `members: []`. It waits until it's told who is in the
   group.
2. **`Add` it.** It gets a copy of everything, but no vote yet, so it can't hold up the others. `about` is
   for what they need to know to reach it, such as its address. They get it back in `members()`.
   The new server hears from the leader before it knows of anyone, so let it answer over the connection
   that the leader made.
3. **`Promote` it** once it has caught up. Until then, that fails with `Behind`, so just try again.

`Remove` takes a server out. Stop it once that's committed. If it was the leader, the others then elect a
new one, which takes about as long as after a crash.

A change is committed when `take_committed` returns `Members` with the same `place`, and can be lost until
then, just like an entry. It's refused with

- `TooEarly` while another change is under way, or right after an election. Try again soon.
- `TooFew` if too few of the servers that would then have a vote are answering, since the group would be
  stuck.
- `Used` if the group ever had a server with this id, or a higher one. That's also so for a server that
  lost its disk: remove it, and add it again under a new id.

To replace a server, add the new one before you remove the old one.

## What to know

- **Save before you send.** The node holds its messages back until you call `saved`. If you call it
  before the data is safely on disk, a crash can lose committed entries.
- **A server that lost its disk must not come back under the same id.** Remove it, and add it with a new
  one. Otherwise it could vote twice, or help elect a leader that's missing entries. A folder that isn't
  there looks like a new server, so make sure that the disk is mounted.
- **An even number of servers is no safer than one less.** Four still need three, so only one may fail, as
  with three. While you replace a server that's fine, but don't stay there for long.
- **`Version` means that the folder is from version 0.1.** This one can't read it.
- **If a save fails, stop that server.** It isn't known what's on disk then. Open the folder again to
  find out.
- **`Damaged` means that the disk changed something after it was saved.** The server won't start, since
  it could be missing committed entries. Damage to the very last save looks just like a crash in the
  middle of it, so that one can't be noticed.
- **The last snapshot and the entries since then are kept in memory.** While one is being made and
  saved, it has to fit there several times over.
- **A leader that's cut off goes on thinking it leads** until it has heard nothing from most of the others
  for `election_ticks`. The group may have a newer leader by then, in a later term. Nothing it's given
  meanwhile gets committed, but what it reads from its own copy may be out of date.
- **A server that was cut off doesn't disturb the group when it comes back.** Servers ask the others
  before they stand for election, and those say no while they hear from a leader.
- **It trusts the servers in the group.** It doesn't protect against one that lies, and doesn't
  encrypt or authenticate messages.
- **If you give up waiting for an entry, it may still get committed later.** Proposing it again can then
  add it twice, so give entries an id if that matters.

## How it's tested

- **Every order of events, on the real code.** Three servers go through every order in which messages can
  arrive, late, repeatedly or never, and in which servers can save, crash, restart and make snapshots. No
  committed entry is lost or changed, and no term gets two leaders. That's also so while servers are
  added, given a vote or removed, and for [a flaw that Raft's own description
  had](https://groups.google.com/g/raft-dev/c/t4xj6dJTP6E) there. This only works for small cases, such
  as two elections with a crash. It proves nothing about longer runs or larger groups.
- **Random failures.** Groups of one to ten servers go through crashes, splits, slow disks, uneven
  clocks, and lost, late and repeated messages, while entries are proposed and servers come and go.
  Nothing committed is lost or changed, and once the trouble stops, the group commits entries again.
  That's also so when fewer than half stay down or cut off, even if they can still send but not hear, or
  the other way round.
- **Power cuts at every step.** On Blood's simulated disk, which can lose or tear whatever wasn't
  flushed, the power goes or the program stops at every single change to the disk. Whole groups also
  run on such disks, with cuts in the middle of saves and disks that fail.
- **The whole demo in a simulated world.** Real servers and clients run on a simulated network, clock and
  disks, while servers crash, lose power, hang, get cut off in one direction or both, and are added and
  removed. A checker then looks for an order in which one correct store could have given all the answers.
- **Real programs.** `demo/kill_test.py` starts three servers, and kills, freezes or replaces them at
  random while clients use them. It checks the answers in the same way.
- **Planted bugs.** 330 bugs were put in on purpose, one at a time. The tests catch each of them.

```sh
blood test --release
blood build raft.demo.main --release -o raft-demo && python3 demo/kill_test.py ./raft-demo
```

## License

MIT
