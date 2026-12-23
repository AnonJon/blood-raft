# raft

[Raft](https://raft.github.io) for [Blood](https://blood-lang.org): several servers keep the same list
of entries, as long as more than half of them are up and can talk to each other.

The group elects a leader. You propose entries to it, and it copies them to the others. An entry is
committed once more than half of the servers have it on disk. From then on it isn't lost, and every
server gets the same entries in the same order.

**This is unfinished, so don't trust it with data you need.** Nothing real has been built on it yet,
and the servers in a group can't be changed while it runs.

There are two packages:

- `raft` does the thinking. It's pure Blood with no capabilities: it does no I/O and has no clock.
- `raft.disk` keeps what a server has to remember in a folder, so that it survives a crash or a power
  cut. You can also bring your own storage.

You bring the network and the timer. Tested with Blood 0.0.19 on macOS (Apple silicon).

## How it works

Each server opens its folder and runs a `Node`:

```blood
let (disk, saved) = raft.disk.Disk.open("data", 1)?
defer raft.disk.Disk.close(move disk)
let node = raft.Node.new(raft.Config { id: 1, voters: [1, 2, 3] }, move saved)?
```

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
            .Snapshot { data, .. } => start_over(data),
        }
    }
    if node.wants_snapshot() { node.snapshot(everything()) }
}
```

Propose an entry with `propose`, which tells you who leads if this server doesn't:

```blood
let place = node.propose(move data)?
```

It's committed when `take_committed` returns an entry with the same `place`. If it returns one with the
same `index` and another `term`, yours was lost and you can propose it again.

A snapshot keeps the list from growing forever. It's whatever you need to rebuild what you made from the
entries so far, as bytes, and it takes their place. You get it back after a restart. A server that was
away for too long gets another server's, and then has to throw away what it had.

`node.role()`, `node.term()` and `node.leader()` say how things stand.

## What to know

- **Save before you send.** The node holds its messages back until you call `saved`. If you call it
  before the data is safely on disk, a crash can lose committed entries.
- **A server that lost its disk must not come back under the same id.** It could vote twice,
  or help elect a leader that's missing entries. A folder that isn't there looks like a new server, so
  make sure that the disk is mounted.
- **If a save fails, stop that server.** It isn't known what's on disk then. Open the folder again to
  find out.
- **`Damaged` means that the disk changed something after it was saved.** The server won't start, since
  it could be missing committed entries. Damage to the very last save looks just like a crash in the
  middle of it, so that one can't be noticed.
- **The last snapshot and the entries since then are kept in memory.** While one is being made and
  saved, it has to fit there several times over.
- **A leader that's cut off goes on thinking it leads** until it hears from the others. The group may
  have a newer leader by then, in a later term. Nothing it's given meanwhile gets committed, but what
  it reads from its own copy may be out of date.
- **A server that was cut off can force a new election when it comes back,** since it has moved to a
  later term meanwhile. The group then settles again.
- **It trusts the servers in the group.** It doesn't protect against one that lies, and doesn't
  encrypt or authenticate messages.
- **If you give up waiting for an entry, it may still get committed later.** Proposing it again can then
  add it twice, so give entries an id if that matters.

## How it's tested

- **Every order of events, on the real code.** Three servers go through every order in which messages
  can arrive, late, repeatedly or never, and in which servers can save, crash, restart and make
  snapshots. No committed entry is lost or changed, and no term gets two leaders. This only works for
  small cases, such as two elections with a crash. It proves nothing about longer runs or larger groups.
- **Random failures.** Groups of two to seven servers go through crashes, splits, slow disks, uneven
  clocks, and lost, late and repeated messages, while entries are proposed. Nothing committed is lost or
  changed, and once the trouble stops, the group commits entries again.
- **Power cuts at every step.** On Blood's simulated disk, which can lose or tear whatever wasn't
  flushed, the power goes or the program stops at every single change to the disk. Whole groups also
  run on such disks, with cuts in the middle of saves and disks that fail.
- **Planted bugs.** 140 bugs were put in on purpose, one at a time. The tests catch each of them.

```sh
blood test --release
```

## License

MIT
