# Contributing

Issues and pull requests are welcome. For a security problem, please read [SECURITY.md](SECURITY.md) first.

## Before you send a change

```sh
blood fmt --check
blood check
blood test
```

These say only a part. What counts are Ethereum's official tests and the tests of the whole client, which nothing runs for you, as there is no CI here. `tools/check.sh FIXTURES` runs all of the first kind, and [docs/TESTS.md](docs/TESTS.md) has the others. Please run those that your change is about, and write in the pull request which ones you ran and how many passed.

## Rules

- A change to Ethereum's rules names the EIP, or the part of the [execution specs](https://github.com/ethereum/execution-specs) that it follows.
- Input can be hostile. A bad block, request or message has to give an error and never end the client. Whatever others can make the client hold or do has a limit, and [docs/LIMITS.md](docs/LIMITS.md) names it.
- A table whose keys others can choose needs a hash with a secret, so `std.SecureMap` and not `std.Map`.
- If something is missing or can't be read, the answer is "not known", and never "invalid" or "valid".
- Native code stays in the few packages that have it now.
- Don't copy code from other clients. Ideas are fine, with credit. Anything else that comes from elsewhere goes into [THIRD_PARTY.md](THIRD_PARTY.md), with its license.
- If a number in the documents changes, measure it again and say how.

## Commits and pull requests

- One change per pull request. Start a commit's subject with the part that it changes, such as `store: refuse a folder of an older format`.
- A bug fix comes with a test that fails without it.
- Coding agents are welcome. You answer for what you send, so read it first, and only report tests that were really run.

By sending a change, you agree that it is under the [GNU General Public License, version 3](LICENSE), like the rest.
