---
# okl-fingerprint: sha256:4349f646777a7eb43be131d665ea5135ad7596785dd62c3604bdf4ca8e3e1494
name: okl-plan
description: Before writing a feature, agree with the person which of this repo's okl lessons it must follow and how it could break each, as a contract the review after writing checks first. Use when planning a feature or a non-trivial change, in plan mode, or when asked to plan against the lessons.
allowed-tools: Bash(okl check:*), Bash(okl show:*), Bash(python3 -m okl check:*), Bash(python3 -m okl show:*)
---

# okl-plan: the planning contract

okl keeps the lessons this repo has learned. This skill finds, before any code exists, the ones a
feature must follow, and writes down how this feature could break each: a contract the person
approves and the review after writing (`okl check --change`) checks first. The steps come from
okl itself (`okl check --plan` prints them): follow them as printed.

It is for features, not every prompt: it adds a step, and pays back where a change is big enough
to break a lesson in more than one place.

## 1. Be on the feature's branch

The contract is kept per branch, in the main checkout's `.okl/contracts/`, which is never
committed. Create or switch to the feature's branch first; on a detached HEAD, okl refuses.

If `okl` is not a command in this shell, use the `okl_bin` value in `.okl/config.json` (in a
worktree, the main checkout's), else `python3 -m okl`, for every `okl` below.

## 2. Write the mechanisms, with the person

Run `okl check --plan`. With no contract yet it prints the file to start from and where it goes.
Write the feature's mechanisms under `## Mechanisms`, one sentence each, in the terms the code
will have: what it will call and from where, what it will read and write (files, databases,
environment, network, output), what it assumes, how it can fail and what it returns or prints
then, what its tests will check, and what its docs will claim. Draft them from the plan you are
making with the person, and ask about any you are unsure of.

## 3. Read every page, then pick

Run `okl check --plan` again. It lists every lesson in scope, ordered by the words it shares with
the mechanisms. A long list comes in pages: page 1 names the command for each further page. Run
each as a command of its own, and read every page before you pick: the order is a hint, not a
cut. Read each lesson you pick in full (`okl show <id>`).

## 4. Write the contract

Under `## Lessons` in the same file, for each lesson you keep: its line as listed, then an
indented `break:` line (how this feature could break it, concretely: a path, a call, an exit
code) and a `check:` line (the test or command that would show it held, where one exists).

## 5. Agree it with the person

Show the contract before any code is written. The person confirms, drops or adds lessons and
edits the breaks. A decision made while planning that should outlive this feature is a lesson:
offer to record it (`okl record`).

## 6. Then build

Write the code. When the Stop hook asks for the review after writing, `okl check --change`
lists the contract's lessons first, with their breaks, and still picks from the rest for what
the plan did not foresee. Where the plan changed during the work, update the contract file: the
review reads it as it is then.

## When it cannot run

- No branch checked out, no okl config here, or a store okl cannot read (it exits 2 and says
  why): say so.
- No okl command starts: say so, and name what you tried.

Never report a plan as checked against the lessons when `okl check --plan` did not run.
