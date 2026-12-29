# Security

This is an experiment. Nobody has audited it, and [Blood](https://blood-lang.org), the language that it is written in, is an early version. Only the newest commit of `main` gets fixes, and releases get them with the next one. Please don't run a validator or keep money with it.

## Report a problem

Please use GitHub's [private vulnerability reporting](https://github.com/alt-research/eth-blood/security/advisories/new) and not a public issue. Say which commit it is about, and add the block, message or test that shows it.

Reports are handled as time allows. Problems are fixed on `main`, and you get credit in the advisory, unless you would rather not be named. If the same block could also split or stop another client, please tell the Ethereum Foundation's [bug bounty program](https://ethereum.org/en/bug-bounty/) first.

## What counts

- A block that is called valid although Ethereum's rules refuse it, or the other way around.
- A block, a request or a message of another node that ends the client, or takes far more time or memory than [LIMITS.md](docs/LIMITS.md) says.
- A call to the Engine API that works without its secret, or a call to the public port that changes the chain or ends more than that port's own process.
- A state on the disk that is wrong after a crash, and that the client doesn't notice.
- A wrong result of the curves, or a wrong signature that is accepted.

## What doesn't count

- What the documents call missing or not tested. [STATUS.md](docs/STATUS.md) has a list for each part.
- Input that only the person who runs the program can choose, such as a genesis file.

A mistake in Blood itself, its compiler or its library belongs [there](https://github.com/anomalyco/blood). Please report it here too if it can be reached through this client.
