# What Blood lacks, or does in its own way

Version 0.0.25. Each of these is something that the compiler has said.

- **No formatter.** `blood fmt` answers "formatting is not implemented yet".
- **The elements of `for x in list` are borrowed**, also if the list is a temporary value. `for x in v.take() { out.push(move x) }` is refused with `view_escapes`. Hand on the whole list, or use `std.mem.replace` on each place.
- **A private field seals the pattern of its struct too.** `catch { mpt.Missing { .. } => ... }` is refused in another package if `Missing` has a private field. `_ =>` or a name works.
- **`panic` and `unreachable` aren't names of the language.** For what can't happen, let the failure through to the caller.
- **A closure keeps the access that it was made with.** `fn f(run: || -> T) { provide { std.sys.MemFs } { run() } }` runs `run` on the real files if the caller had those. Put `provide` around the place where the closure is made.
- **`catch { why => ... }` can't print `why` if several types may arrive there**, only drop it or raise it again. Give each type an arm. The last arm may be a name, if only one type is left for it.
