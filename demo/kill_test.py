#!/usr/bin/env python3
"""Runs three real servers, and kills or freezes them at random while clients use them.

    blood build raft.demo.main --release -o raft-demo
    python3 demo/kill_test.py ./raft-demo [SECONDS]

It writes down every request and answer, and then checks whether one correct store could have given
those answers, in an order that fits when they were given.
"""
import os, random, signal, subprocess, sys, tempfile, threading, time

BINARY = os.path.abspath(sys.argv[1])
SECONDS = float(sys.argv[2]) if len(sys.argv) > 2 else 30
PORTS = [int(p) for p in os.environ.get("PORTS", "7111,7112,7113").split(",")]
SERVERS = ",".join(f"127.0.0.1:{p}" for p in PORTS)
CLIENTS = 6


class Server:
    def __init__(self, i, folder):
        self.i, self.dir, self.log = i, f"{folder}/{i}", open(f"{folder}/{i}.log", "a")
        self.start()

    def start(self):
        self.p = subprocess.Popen([BINARY, "serve", str(self.i), "--dir", self.dir, "--servers", SERVERS], stdout=self.log, stderr=self.log)

    def send(self, s):
        self.p.send_signal(s)


def ask(*words):
    r = subprocess.run([BINARY, *words, "--servers", SERVERS], capture_output=True, text=True)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def client(n, until, ops):
    r = random.Random(n)
    k = 0
    while time.time() < until:
        # New keys all the time, since long histories take too long to check.
        key = f"k{int((until - time.time()) * 2)}-{r.randrange(2)}"
        kind = r.choice(["get", "get", "set", "add", "add", "delete"])
        k += 1
        value = {"set": str(n * 100000 + k), "add": str(r.randint(1, 3))}.get(kind)
        words = [kind, key] + ([value] if value else [])
        start = time.monotonic()
        code, out, err = ask(*words)
        end = time.monotonic()
        if code == 0:
            answer = out
        elif "there's no" in err:
            answer = None
        elif "no answer" in err:
            end, answer = None, "?"
        else:
            sys.exit(f"{words}: {err}")
        ops.append((key, kind, value, start, end, answer))


def does(kind, value, held):
    """What a correct store answers, and holds afterwards."""
    if kind == "get":
        return held, held
    if kind == "set":
        return "ok", value
    if kind == "delete":
        return ("ok" if held is not None else None), None
    held = str(int(held or 0) + int(value))
    return held, held


def makes_sense(ops):
    must = sum(1 << i for i, o in enumerate(ops) if o[4] is not None)
    seen, todo = set(), [(0, None)]
    while todo:
        done, held = todo.pop()
        if done & must == must:
            return True
        first = min(o[4] for i, o in enumerate(ops) if not done >> i & 1 and o[4] is not None)
        for i, (_, kind, value, start, end, answer) in enumerate(ops):
            if done >> i & 1 or start > first:
                continue
            got, after = does(kind, value, held)
            state = (done | 1 << i, after)
            if (end is None or got == answer) and state not in seen:
                seen.add(state)
                todo.append(state)
    return False


def main():
    r = random.Random()
    with tempfile.TemporaryDirectory() as folder:
        servers = [Server(i + 1, folder) for i in range(3)]
        try:
            ops, until = [], time.time() + SECONDS
            clients = [threading.Thread(target=client, args=(n, until, ops)) for n in range(CLIENTS)]
            for c in clients:
                c.start()
            kills = freezes = 0
            while time.time() < until - 3:
                time.sleep(r.uniform(0.2, 2))
                s = r.choice(servers)
                if r.random() < 0.6:
                    s.send(signal.SIGKILL)
                    s.p.wait()
                    kills += 1
                    time.sleep(r.uniform(0, 1.5))
                    s.start()
                else:
                    s.send(signal.SIGSTOP)
                    freezes += 1
                    time.sleep(r.uniform(0.1, 6 if r.random() < 0.3 else 1.5))
                    s.send(signal.SIGCONT)
            for c in clients:
                c.join()
            down = [s.i for s in servers if s.p.poll() is not None]
            # The last one to come back may still be catching up.
            for _ in range(20):
                time.sleep(0.5)
                states = [l.split(", ")[-2:] for l in ask("status")[1].split("\n")]
                if all(s == states[0] for s in states):
                    break
            for s in servers:
                s.send(signal.SIGKILL)
                s.p.wait()
            # Everything again from what's on disk.
            before = {}
            for o in ops:
                before.setdefault(o[0], []).append(o)
            for s in servers:
                s.start()
            some = r.sample(sorted(before), min(20, len(before)))
            for key in some:
                start = time.monotonic()
                code, out, err = ask("get", key)
                if code and "there's no" not in err:
                    sys.exit(f"after a full restart, {key}: {err}")
                before[key].append((key, "get", None, start, time.monotonic(), out if code == 0 else None))
            wrong = [k for k, o in before.items() if not makes_sense(o)]
            unsure = sum(o[4] is None for o in ops)
            slowest = max(o[4] - o[3] for o in ops if o[4] is not None)
            print(f"{len(ops)} requests on {len(before)} keys, {unsure} without an answer, slowest {slowest:.1f} s; {kills} kills, {freezes} freezes")
            if down:
                sys.exit(f"servers stopped by themselves: {down}")
            if any(s != states[0] for s in states):
                sys.exit(f"the servers don't hold the same: {states}")
            if wrong:
                sys.exit(f"wrong answers about {wrong}: {before[wrong[0]]}")
            print("all answers make sense, also after killing all servers at once")
        finally:
            for s in servers:
                s.send(signal.SIGCONT)
                s.p.kill()


main()
