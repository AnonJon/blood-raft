# raft

[Raft](https://raft.github.io) for [Blood](https://blood-lang.org): several servers keep the same list
of entries, as long as more than half of them are up and can talk to each other.

The group elects a leader. You propose entries to it, and it copies them to the others. An entry is
committed once more than half of the servers have it on disk. From then on it isn't lost, and every
server gets the same entries in the same order.

**This is unfinished, so don't trust it with data you need.** Writing to disk is up to you, and the
list only ever grows: there are no snapshots yet, so a restarted server goes through all of it again.

- Pure Blood, with no capabilities: it does no I/O and has no clock. You bring the network, the disk
  and the timer.
- Tested with Blood 0.0.19 on macOS (Apple silicon).

## How it works

Each server runs a `Node`. Tick it at a steady pace, hand it the messages that arrive, propose entries
to it if it leads, and then do what it asks:

```blood
/// Call this after every `tick` and `receive`, and after proposing.
fn act(mut node: raft.Node) needs { std.sys.Fs } fails { std.sys.IoError } {
    while node.to_save() is .Some(new) {
        save(new)?              // Must be on disk, not only written, before the next line.
        node.saved(new)
    }
    for m in node.take_messages() { send(m) }
    for c in node.take_committed() { apply(c) }
}
```

`save` writes `new.state` first. Then it drops all entries on disk after the first `new.keep`, and adds
`new.entries`.

Start a server with what it last saved, or `raft.State {}` and `[]` the first time:

```blood
let node = raft.Node.new(raft.Config { id: 1, voters: [1, 2, 3] }, state, move entries)?
```

Propose an entry with `propose`, which tells you who leads if this server doesn't:

```blood
let place = node.propose(move data)?
```

It's committed when `take_committed` returns an entry with the same `place`. If it returns one with the
same `index` and another `term`, yours was lost and you can propose it again.

`node.role()`, `node.term()` and `node.leader()` say how things stand.

## What to know

- **Save before you send.** The node holds its messages back until you call `saved`. If you call it
  before the data is safely on disk, a crash can lose committed entries.
- **A server that lost its disk must not come back under the same id.** It could vote twice,
  or help elect a leader that's missing entries.
- **A leader that's cut off goes on thinking it leads** until it hears from the others. The group may
  have a newer leader by then, in a later term. Nothing it's given meanwhile gets committed, but what
  it reads from its own copy may be out of date.
- **A server that was cut off can force a new election when it comes back,** since it has moved to a
  later term meanwhile. The group then settles again.
- **It trusts the servers in the group.** It doesn't protect against one that lies, and doesn't
  encrypt or authenticate messages.
- **If you give up waiting for an entry, it may still get committed later.** Proposing it again can then
  add it twice, so give entries an id if that matters.
- The servers in a group can't be changed while it runs.

## How it's tested

- **Every order of events, on the real code.** Three servers go through every order in which messages
  can arrive, late, repeatedly or never, and in which servers can save, crash and restart. No committed
  entry is lost or changed, and no term gets two leaders. This only works for small cases, such as two
  elections with either one proposed entry or one crash. It proves nothing about longer runs or larger
  groups.
- **Random failures.** Groups of two to seven servers go through crashes, half-finished saves, splits,
  slow disks, uneven clocks, and lost, late and repeated messages, while entries are proposed. Nothing
  committed is lost or changed, and once the trouble stops, the group commits entries again.
- **Planted bugs.** The tests catch each of 56 bugs that were put in on purpose, one at a time.

```sh
blood test --release
```

## License

MIT
