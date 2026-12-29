# What Blood lacks, or does in its own way

Version 0.0.25. Each of these is something that the compiler has said.

- **No formatter.** `blood fmt` answers "formatting is not implemented yet".
- **The elements of `for x in list` are borrowed**, also if the list is a temporary value. `for x in v.take() { out.push(move x) }` is refused with `view_escapes`. Hand on the whole list, or use `std.mem.replace` on each place.
- **A private field seals the pattern of its struct too.** `catch { mpt.Missing { .. } => ... }` is refused in another package if `Missing` has a private field. `_ =>` or a name works.
- **`panic` and `unreachable` aren't names of the language.** For what can't happen, let the failure through to the caller.
- **A closure keeps the access that it was made with.** `fn f(run: || -> T) { provide { std.sys.MemFs } { run() } }` runs `run` on the real files if the caller had those. Put `provide` around the place where the closure is made.
- **`catch { why => ... }` can't print `why` if several types may arrive there**, only drop it or raise it again. Give each type an arm. The last arm may be a name, if only one type is left for it.
- **A closure parameter is gone after a loop in which another closure has used it.** The compiler refuses this with "reading from an uninitialized or already-moved slot". Without the loop it is fine. Put the loop into a function of its own and hand the parameter on.

  ```
  fn call(f: |u64| -> u64) -> u64 { f(1) }

  fn total(look: |u64| -> u64) -> u64 {
      let sum: u64 = 0
      for i in 0..3 { sum += call({ x => look(x + i) }) }
      sum + look(1)       // refused here
  }
  ```
- **A closure that captures something can't be kept in a `let`.** Write it where it is passed on, or make it a function.
- **`pkg/http` has no `serve` that takes a `HeadGate`.** Who wants to look at the head before the body is read has to write the loop around `Reactor.dispatch_service_gated_sockets`.
- **A reactor with one route hands on every request**, whatever its path and method. With `b.add(.Post, "/", 1)` alone, `PUT /x` arrives in `App.handle` as if it were `POST /`. Look at both yourself.
- **`pkg/jsonrpc`'s `Server` takes a pure handler**, so its methods can't use a service. Its parser and its errors are fine without it.
- **A package that provides a layer on another one's C code needs `ffi: Ffi { symbols: [] }`**, though it has no C code itself.
- **A closure parameter is also gone after a loop with `fork`**, though the task doesn't use it. The compiler refuses the call with "reading from an uninitialized or already-moved slot". Make what the closure does a service.

  ```
  fn run(x: std.sync.Shared<std.sync.Atomic<u64>>, go_on: (u64) -> bool) needs { std.tasks.Tasks } {
      scope {
          let tasks: Vec<std.tasks.Task<(), std.tasks.NoError>> = []
          for _ in 0..2 {
              let task: std.tasks.Task<(), std.tasks.NoError> = fork { count(x) }
              tasks.push_linear(move task)
          }
          while go_on(1) { }       // refused here
          for task in move tasks { std.tasks.Task.join_ok(move task) }
      }
  }
  ```
- **`a && f(all[0] ?? [])` is refused** with "borrowed register defined by a non-borrowing op", if `all` is a `Vec<Option<Vec<u8>>>`. Without `a &&` it is fine. `all[0] is .Some(it) && f(it)` works.
- **A layer can't change its own `let`.** State that changes goes into a `Shared<Mutex<..>>` or an atomic value that the layer gets.
- **`std.sys.Net` doesn't say who has opened a connection.** `accept_nonblocking` gives only the descriptor. `std.os.peer_addr` has only IPv4. `std.os.Libc.getpeername` with `std.os.sockaddr_decode` knows both kinds, but needs `std.os.Libc` from the program, and a package that provides that needs `ffi`. The simulated network has nothing for it. `net.Callers` stands between.
- **No AES by itself.** The standard library has it only inside of AES-GCM, so `pkg/keys` has its own for counter mode.
- **Without `--lto full`, small functions of another package aren't inlined**, also with `--opt 3`. Ten pairs of the bn254 pairing take 4.5 ms without it and 2.5 ms with it.
- **The linker decides about speed too.** With the same clang and `--lto full`, the EVM is about 10 % faster if `ld.lld` links it than if GNU `ld` does, which `blood build` takes where there is no `ld.lld`. `readelf -p .comment PROGRAM` says which one it was. So compare only programs from the same linker.
- **`std.sys.Fs.write` syncs the file and its folder**, as its documentation says, and that took 3.5 ms each time on a server. `write_atomic` does the same without a sync. So don't write clocks with `write` while something is measured.
- **There is no safe way to give C a list of pointers.** An `extern service` takes slices and structs. For a C function with `const T *const points[]` a few lines of C have to make the list, as in `pkg/bls12/sums.c`.
- **`blood bench` runs no function with `needs`**, also if the service has a default. `provide` the service inside the benchmark.
- **A package whose tests provide a layer that stands on C code** needs `ffi: Ffi { symbols: [] }`, although it declares no C function itself.
- **A closure can go on under a lock only as it is.** `with_mutex(lock, look)?` works for a parameter `look: |mut T| -> R fails E`. `with_mutex(lock) { m => look(m)? }` is refused. With a closure that is written there, `with_mutex` raises the failure itself, and a `?` after it is refused.
- **A `Vec<str>` that a function returns counts as borrowed from its `str` parameter**, also if each part was cloned and with `from {}`. Keep the text, and split it where the parts are used.
- **`all { .. }` can't take an outer value with it.** Its arms can't `move` one or change one. Put it into a `Shared<Mutex<Option<T>>>`, and take it out there.
- **A block after a call can't stand in the head of `if`, `while` or `for`**: `if o.look { d => d.x }` needs parentheses, `if (o.look { d => d.x })`.
- **`kv.KvDb.scan_at` can't stop early**, and there is no `scan_each_while` for a snapshot. `KvDb.rows_at` in our copy can (`vendor/kv/look.blood`).
- **A method of a `priv struct` can't be called with a dot from another file of the package**, although the function itself isn't `priv`: `t.find(key)` is refused there, and works again once neither of the two is `priv`.
- **`kv` writes compressed blocks with a second checksum inside**, the one of zstd, and compares both with every read. For a block of 16 KB that is a tenth of the time of a lookup. There is no option for it, neither in `kv` nor in `std.compress.zstd.compress_with_scratch_into`.
- **`std.os` can read the limit of open files, but not raise it.** `pkg/open_files` declares `setrlimit` itself.
- **An error that a closure's type leaves open (`fails E`) can't be caught**, only handed on with `?`, not even beside other types that are named in the `catch`. So `fn f(read: |u64| -> () fails E) -> bool { try { read(1)?; true } catch { _ => false } }` is refused. Do without `E` if the function has to catch, or let the closure give back a `Result`.
- **A struct that is declared `linear` is never `Shareable`**, so a layer of a shareable service can't get one, whatever is in it. Without the word it can, though the struct is linear anyway through its field, and the compiler still insists that it is closed. A bare `std.sync.Shared<std.sync.Mutex<T>>` can be given to it as well. If no field is linear either, as in `kzg.Setup`, nobody notices any more that the struct is never freed.

  ```
  pub shareable service Count { fn next() -> u64 }
  linear struct Inner { n: u64 }
  pub linear struct Box { priv work: std.sync.Shared<std.sync.Mutex<Option<Inner>>> }   // fine as `pub struct Box`
  pub layer Counted(b: Box): Count {                                                    // refused here
      fn next() -> u64 { b.work.with_mutex { it => if it is .Some(_) { 1 } else { 0 } } }
  }
  ```
- **A closure parameter can't go into a parallel callback.** `parallel_for(n) { i => read(i) }` is refused with "Generic captures … must be Shareable" if `read` is a parameter of the function around it. Build the closure inside of the callback, or give the function a value with a trait.

  ```
  fn each(n: u64, read: |u64| -> ()) needs { std.tasks.Tasks } { std.tasks.parallel_for(n) { i => read(i) } }     // refused

  pub trait Reader { fn read(from: Self, i: u64) }
  fn each<R: Reader + std.Shareable>(n: u64, from: R) needs { std.tasks.Tasks } { std.tasks.parallel_for(n) { i => from.read(i) } }
  ```
- **A function that calls its callback inside of a `scope` can't get one that fails**, although it is accepted itself. Only the call is refused, with "this `fail` raises a type the signature does not name". Also if the callback is only handed on there. So the `scope` has to stand where the closure is written, as `pkg/chain/helped.blood` shows.

  ```
  fn one() -> u64 { 1 }
  fn both(read: |u64| -> u64 fails E) -> u64 needs { std.tasks.Tasks } fails { E } {
      scope {
          let task = fork { one() }
          defer { let _ = task.join_ok() }
          read(3)?
      }
  }
  struct Odd { n: u64 }
  fn even(n: u64) -> u64 fails { Odd } { if n % 2 == 1 { fail Odd { n } } else { n } }
  fn f() -> u64 needs { std.tasks.Tasks } fails { Odd } { both { n => even(n)? }? }     // refused here
  ```
- **`Shared.with` hands on no failure**, unlike `Shared.with_mutex`. Let the closure give back a `Result` whose type stands at the `let`.
- **Locks and atomic values in a `Vec` need detours**, since they are linear: `Vec.new_linear()`, `push_linear`, and `let all: [std.sync.Mutex<T>] = v.view_linear()` before `all[i].with { .. }`. In the end each has to be taken out by hand.
- **There is no lock for many readers and one writer** in the standard library.
- **A lock moves what it guards out of its place, and back afterwards.** `Mutex.with` and `Shared.with_mutex` load the whole value, lend it to the closure and store it, all under the lock. So the size of a struct counts, also if the closure reads one number of it, and with many tasks these bytes go from core to core each time. What lies behind a pointer stays where it is. So put a large struct into a `Vec` of one:

  ```
  struct Wide { many: [u64; 200], n: u64 }
  let slow = std.sync.Shared.new_mutex(Wide { many: [1; 200], n: 0 })      // moves 1,608 bytes twice for each look
  struct Slim { one: Vec<Wide> }
  let quick = std.sync.Shared.new_mutex(Slim { one: [Wide { many: [1; 200], n: 0 }] })     // moves 24
  ```

  500,000 looks by each of 1, 4 and 12 tasks took 128, 523 and 856 ns each with the first and 81, 296 and 440 with the second. `std.mem.size_of<T>()` says how large a struct is. The client's database had 1,616 bytes there. Now it has about 200, which, with the next point and more maps for each file, brought a full block from 105 to 88 ms.
- **A lock sends waiting tasks to sleep almost at once.** They look 40 times, and not at all if another one sleeps already. To sleep and be woken up takes longer than most looks. If a lock is held for less than a microsecond, ask some hundred times first with `is_locked` and `try_with`, as `soon` does in `pkg/store/disk.blood`.
- **Tasks can't share a map of a file.** `std.ReadMap` and `std.SharedReadMap` are declared `linear`, so each map needs a lock. For a file that all read, map it several times.
- **`std.hash.wyhash` has collisions that anybody can write down, whatever the seed is.** It multiplies word by word, and a word of 8 bytes that equals its public constant makes the state 0, so everything before it is forgotten. With this, 100 keys have one hash:

  ```
  test "one hash for all" {
      let same: Vec<u64> = []
      for i in 0..100u64 {
          let key: Vec<u8> = Vec.filled(16u64, i.to_u8())
          for j in 0..8u64 { key[8 + j] = (0xe703_7ed1_a0b4_28db >> 8 * j & 255).to_u8() }
          same.push(std.hash.wyhash(key, 7))
          assert same[i] == same[0]
      }
  }
  ```

  A secret seed doesn't help, and neither does mixing the finished hash with a secret. `std.crypto.SipKey.hash13` is the one for keys that others choose. `kv` uses `wyhash` for the filters of its files ([what that costs](DESIGN.md#keys-that-others-choose)).
- **`std.Map` and `std.Set` have no seed either**, as their description says: the hash is multiplied by a public number. 40,000 keys that somebody chose take 1.3 s to put in, and any others 1 ms. For keys that others choose there is `std.SecureMap`.
- **`std.SecureMap` gives a place only to text and bytes.** `with_value_mut` changes a value at its place, but only `index_of_str_opt` and `index_of_slice_opt` find one. With another type of key, a value has to be taken out and put back, or the map holds places in a list of one's own, as in `pkg/live/pool.blood`.
- **`match` can't bind a part of an enum so that it can change.** `match turn { .Done { left, times, seen } => { seen = now } }` changes a copy or is refused. Put what changes into a struct beside the enum.
- **glibc keeps gigabytes.** The runtime sets glibc's threshold for `mmap` to 32 MiB once, so every buffer below that lives in the heap of a thread, which keeps it. With 151 threads and answers of 2 to 30 MB, the client held 5.3 GB, and 1.7 GB with `MALLOC_ARENA_MAX=4`. `std.mem.trim_heap` would have to be called again and again. `pkg/heap` sets the limits with three lines of C instead, after the runtime has made its own settings.
- **`http` copies a whole answer twice and forgets it early.** What a `WorkerHandler` replies goes into the reactor's buffer, which keeps its size, and from there into the connection's queue. `on_close` comes right after that, before the first byte is sent. `Outcome.Pull` copies only small pieces, and its `on_close` comes when all has been sent, but the connection ends with it.
- **A closure parameter that is called in a loop within `try` or within another closure** passes `blood check`, and `blood build` refuses it: "[lower] unsupported ownership: BIR ownership rule UseUninit". There is no small example yet. A service in place of the parameter works.
- **Two functions that call each other through closures** pass `blood check`, and `blood build` refuses them: "unsupported link: bad_callback". `pkg/roots` hands on names that were made before instead of a closure that makes them.

  ```
  fn even(n: u64, other: |u64| -> bool) -> bool { if n == 0 { true } else { other(n - 1) } }
  fn odd(n: u64) -> bool { if n == 0 { false } else { even(n - 1) { m => odd(m) } } }
  ```
- **A function with `fails E` for its callback can't need `std.tasks.Tasks` as well**: "undeclared_failure … use a callback contract that permits forwarding", at the caller. Without `needs` it is fine. So `run_block` in `pkg/chain`, whose callback reads the state, ends before the roots, and `compare` makes them on all cores.

  ```
  fn many(items: Vec<u64>) -> u64 needs { std.tasks.Tasks } { let all = std.tasks.par_map(items) { it => it + 1 }; all[0] }
  fn both(mut sum: u64, read: |mut u64| -> () fails E) -> u64 needs { std.tasks.Tasks } fails { E } {
      read(mut sum)?
      many([sum])
  }
  fn try_it(n: u64) -> u64 needs { std.tasks.Tasks } fails { std.NotFound } {
      let sum = n
      both(mut sum) { mut x => if x == 9 { fail std.NotFound {} }; x += 1 }?     // refused here
  }
  ```
- **A function can't be the default value of a parameter.** The EVM has `read_transaction` and `read_transaction_by`, and the first calls the second with its own function.
- **A private method of a private struct can't be called from another file of the package**, not even by a test ("no method"), though a private function can. `look_at` in `pkg/seek` is a function for that reason.
- **The end of a range can't be an `if` with bare numbers.** `for _ in 0..if c { 2 } else { 1 } { .. }` is refused with "the literal has no type from its slot". `0..if c { 2u64 } else { 1 }` is fine.
- **Nothing in a program holds a trap.** An index that is too high, an overflow, a full stack or a failed `assert` ends the process with exit code 101, also in a task of `all { }`, in a `WorkerPool`, or in a function that C calls. Only a library build has a border, for the program around it. So what a stranger can reach has to be right, or in a process of its own (`pkg/apart`).

  ```
  fn bad(n: u64) -> u64 { let v: Vec<u64> = [1]; v[n] }
  pub fn main() -> u8 { provide { std.tasks.PoolTasks } { let _ = all { bad(7), 1u64 } }; 0 }     // exit 101
  ```
- **`std.sys.Unix` isn't shareable**, so a layer of a shareable service can't need it. `std.os.unix_connect` and `unix_listen_with_mode` need only `std.os.Libc`.
- **`all { }` with a closure that is handed on, or with many branches that fail in different ways**, passes `blood check`, and `blood build --release` refuses it: "BIR ownership rule UseUninit". Two of the branches in a function of their own help.
- **`std.tasks.for_n_bounded` with a loop over linear values in its closure** passes `blood check`, and `blood build` refuses it: "unsupported link: bad_callback". The loop in a function of its own is fine, as `answer_some` in `pkg/apart/near.blood`.
- **A layer whose body calls `std.os.exit`** can be provided only in `main`. A function that `main` calls has to give back a code, and `main` ends with it.
- **An `impl` for a type of another package is refused, also in a package that shares the interface with it**: `impl apart.Goes for net.News` in `pkg/peers`. Plain functions, or a struct of its own around the value, do the same.
