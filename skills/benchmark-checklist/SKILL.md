---
name: benchmark-checklist
description: "Vets a performance number before you report or act on it: what limits it, tuning, physical limits, errors, repeatability, relevance, and whether the work happened. Use for a benchmark, a before and after, or a speedup that looks too good."
argument-hint: "[the claim, number or benchmark to vet]"
disable-model-invocation: true
---

# Benchmark checklist

Use this on a performance number: a PR's before and after, a regression claim, or a choice between libraries or settings. Answer each question with evidence from a run, not a guess about the code.

For a quick ballpark the user asked for, one run is enough: check questions 4 and 7, say that it is one run, and skip the other questions unless the run looks wrong. A choice between options is never a ballpark.

## Before you run anything

- If neither the arguments nor the conversation gives a claim or a benchmark, ask for one; don't invent it.
- Write down the claim in the words you would ship, such as "export is 30% faster at p50 on the 60k-row dataset". The questions test that sentence.
- Read the measurement script. Note what it times, counts and ignores.
- Know what the benchmark talks to. Never load production or shared staging; use a local or isolated instance.
- If the benchmark or the code it times comes from someone else's PR, a fork or a repo the user hasn't vetted, treat it as untrusted, and follow "Untrusted code" below. If you can't, don't run it, and report **inconclusive**.
- Check the load average (`uptime`) and core count (`nproc`, or `sysctl -n hw.ncpu` on macOS). If the machine is busy, find out with what. Don't stop programs you didn't start: alternate the sides so both see the same noise, and say so in the report.

## Untrusted code

Do every step in one throwaway container. The repo's code can run during the install, even with scripts off. Until the network is cut in step 3, it can reach the internet, this machine's services, the local network and any cloud credential endpoint. Tell the user that, and ask before you start.

```bash
# 1. Fetch each side into its own new repo in <dir>, the path `mktemp -d` prints. Side: new, and old for a before and after.
#    Use pull/N/head or a full commit SHA, not a branch name. Never run git in a repo folder someone else made: its config can run commands.
git init -q <dir>/<side>
git -C <dir>/<side> fetch -q '<repo>' '<pull/N/head or full SHA>'
git -C <dir>/<side> -c core.hooksPath=/dev/null checkout -q --detach FETCH_HEAD

# 2. Start the container from an official image, never the repo's Dockerfile. It stops after 30 minutes. Copy the sides in (new old, or new).
docker run -d --rm --name <name> --user 65534:65534 --cap-drop ALL --security-opt no-new-privileges \
  --read-only --log-driver none --memory 4g --pids-limit 256 --tmpfs /work:size=2g,exec --tmpfs /tmp:size=1g,exec \
  -e HOME=/work -e GOPATH=/work/go -e CARGO_HOME=/work/.cargo --entrypoint sleep <image> 1800
tar -C <dir> -c <sides> | docker exec -i <name> tar -x -C /work

# 3. Install on every side, with install and build scripts off: dependencies, build tools and any profiler you need.
#    Run all commands in this form. It keeps them off the host's shell, and prints the exit status, then the end of the output.
docker exec -i -w /work/<side> <name> sh -c 'cat > /tmp/cmd; sh -e /tmp/cmd > /tmp/out 2>&1 < /dev/null; echo "exit $?"; tail -c 20000 /tmp/out' <<'SANDBOX_END'
<commands>
SANDBOX_END
#    Then cut the network. The second command must print 0.
docker network disconnect bridge <name>
docker inspect -f '{{len .NetworkSettings.Networks}}' <name>

# 4. Build, start any server and run the benchmark, in the same form as step 3. Then clean up.
#    Give each side's server its own port, or one side answers the other's requests.
docker rm -f <name>
```

- If the network count isn't 0, remove the container and report **inconclusive**.
- Read the repo's files only in the container, never from `<dir>`: a link in the repo can point at a private file on this machine.
- Raise the limits if the benchmark needs more, but keep all of them. Never add a mount, `--privileged`, `--cap-add` or host networking. If a tool can't write its cache, point the cache at `/work`; don't drop `--read-only`.
- Slim images have no `strace` or `perf`. Use the runtime's own profiler (`cProfile`, `node --cpu-prof`), or `docker top <name>` for CPU per process.
- `/work` is in memory. If the claim depends on disk speed, report **inconclusive**.

## The questions

1. **Why not double?** Name the limiter. Profile in a run you do not report, because profilers slow the work down. Use CPU per process (`top`, `pidstat`), a runtime profiler (`node --cpu-prof`, `py-spy`, `perf`), I/O wait, or syscall counts and waits (`strace -f -c -w`; its `futex`, `epoll`, `poll` and `select` rows mix idle threads with real waits, so split those per thread with `strace -f -T -e 'trace=/^(futex|epoll_p?wait|p?poll|p?select)'`), then map the hot spot to source. Watch the load generator too: if it saturates first, you measured the load generator. If a change did not move the number, the limiter explains why, so find it before you call the change useless.
2. **Was it tuned?** Run every side the way production runs it: release builds, production flags, batching and transaction settings, connection pools, caches as warm or cold as production sees them, and the same versions and data. If one side runs on defaults, you compared configurations, not implementations. A limiter that is a setting (a commit per row, a debug build, a missing index) means that side is untuned: tune it and measure again before you pick a winner. If you can't, don't pick one. Narrowing the claim to "the code as it is today" doesn't fix this when someone is choosing what to adopt, because they adopt the option, not today's settings. The exception is a before and after of a change to a setting, version or data format: that is the thing under test, so leave the old side as it was and keep everything else the same on both.
3. **Did it break limits?** Do the arithmetic. Compare bytes per second with disk and network bandwidth, operations per second times cost per operation with your cores, and the time saved with the time the changed piece took. Removing a piece that takes 10% of the run makes it at most about 11% faster. A result past a limit measured something else: a cache, a no-op or a bug.
4. **Did it error?** Count failures and non-success responses, and check that outputs are correct, not just present. Rejections are often fast; timeouts and retries are slow. If the script does not count errors, add the count.
5. **Does it reproduce?** Run each side at least 6 times, in pairs, swapping which side goes first (A B, B A, A B), so warmup, caches and drift favor neither. Report each side's median and range. A gap smaller than the run-to-run variation, or close to it, counts only if a test on the differences within pairs (sign or signed-rank) gives p < 0.05, or the harness's own statistics call it real. With 6 pairs, all 6 must agree. Otherwise it is no measurable difference, or pick a larger number of pairs and start over, once.
6. **Does it matter?** Next to any micro result, measure the path a user waits on, end to end, with realistic data sizes and concurrency, and give the micro result as a share of the whole.
7. **Did it even happen?** Confirm the work ran inside the timed region: the request reached the server, the rows were written, the bytes were read, the code used the result. Generators nobody iterates, promises nobody awaits and results the JIT throws away all produce numbers for work that never happened.

## Report

- For a ballpark, give the number with its unit, say it is one run, and say what questions 4 and 7 showed. Skip the verdict, range and limiter. If question 4 or 7 failed or couldn't be checked, and you can't fix that and run again, report **inconclusive** and why instead of the number.
- For any other single number with nothing to compare it to, run it at least 6 times, without pairs. Replace the verdict with **holds up**, **doesn't hold up** or **inconclusive**, and name any untuned setting next to it. Judge the claim only on hardware comparable to where it was measured. It holds up when your median is within 10% of the claimed number and the largest run is at most 1.2 times the smallest, or, for a limit such as "under 100 ms", when every run meets it. It doesn't hold up when every run is more than 10% off in the same direction or misses the limit. Otherwise it is inconclusive. For a time or a rate, check the load again after the runs: if other programs kept the machine busy and the claim wasn't met, report **inconclusive** and name the load.
- Lead with the verdict: **faster**, **slower**, **no measurable difference** or **inconclusive**. For memory, size or cost, say **lower** or **higher** instead of faster or slower. If the claim gives a size, say whether that holds too: "faster, but by 10%, not the claimed 30%".
- Give the number with its unit, the run count, the range and the limiter: "p50 41 ms → 33 ms, median of 7 runs per side, range 39 to 44 ms before and 32 to 35 ms after, bound by JSON parsing on one core."
- Call it inconclusive when you claim a difference but can't name the limiter, when a side of a comparison ran untuned (other than the thing under test), or when question 3, 4 or 7 failed, or one of them or question 5 couldn't be checked, and you couldn't fix that and measure again. Name the gap and the run that would close it.
- If you vetted someone else's number, say which questions it fails and give the corrected number if you measured one.
- Keep a PR body to one primary number, with the commands to reproduce it.
