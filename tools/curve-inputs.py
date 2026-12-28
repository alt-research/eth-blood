#!/usr/bin/env python3
"""Makes inputs for the precompiled contracts on curves, to compare two implementations.

    tools/curve-inputs.py CONTRACT COUNT SEED [KZG_CASES] > inputs
    contracts answer CONTRACT inputs > answers

CONTRACT is 8 (pairing on bn254), 10 (KZG point evaluation), or 11 to 17 (BLS12-381). Each line is an input in hex. The same
arguments always give the same lines. `contracts` is `apps/contracts`, built. Another implementation has to give the same
answers for the same lines.

KZG_CASES is for contract 10: the folder of the consensus specs' tests for `verify_kzg_proof`, whose inputs are used.

The points are random multiples of the generators, which are easy to make without any library: sums, equal and opposite
points, pairings with the product 1, the point at infinity, and now and then a point outside the group. About a third of the
inputs is then damaged: a bit is turned, a number is put in that is too large or close to a limit, two numbers trade places,
or the end is missing.
"""
import glob
import hashlib
import os
import random
import re
import sys

if len(sys.argv) < 4:
    sys.exit(__doc__)
contract, count = int(sys.argv[1]), int(sys.argv[2])
random.seed(int(sys.argv[3]) * 100 + contract)
if contract == 10 and len(sys.argv) < 5:
    sys.exit("contract 10 needs the folder with the cases of verify_kzg_proof")

# Both primes leave 3 if divided by 4, so a root is a power. A number of the field Fp2 is a pair: the real part first.
if contract == 8:
    p = 21888242871839275222246405745257275088696311157297823662689037894645226208583
    r = 21888242871839275222246405745257275088548364400416034343698204186575808495617
    B1, width = 3, 32
    ninth = pow(82, -1, p)
    B2 = (27 * ninth % p, -3 * ninth % p)
    G1 = ((1, 0), (2, 0))
    G2 = (
        (10857046999023057135944570762232829481370756359578518086990519993285655852781,
         11559732032986387107991004021392285783925812861821192530917403151452391805634),
        (8495653923123431417604973247489272438418190587263600148770280649306958101930,
         4082367875863433681332203403145435568316851327593401208105741076214120093531),
    )
else:
    p = 0x1a0111ea397fe69a4b1ba7b6434bacd764774b84f38512bf6730d2a0f6b0f6241eabfffeb153ffffb9feffffffffaaab
    r = 0x73eda753299d7d483339d80809a1d80553bda402fffe5bfeffffffff00000001
    B1, B2, width = 4, (4, 4), 64
    G1 = (
        (0x17f1d3a73197d7942695638c4fa9ac0fc3688c4f9774b905a14e3a3f171bac586c55e83ff97a1aeffb3af00adb22c6bb, 0),
        (0x08b3f481e3aaa0f1a09e30ed741d8ae4fcf5e095d5d00af600db18cb2c04b3edd03cc744a2888ae40caa232946c5e7e1, 0),
    )
    G2 = (
        (0x024aa2b2f08f0a91260805272dc51051c6e47ad4fa403b02b4510b647ae3d1770bac0326a805bbefd48056c8c121bdb8,
         0x13e02b6052719f607dacd3a088274f65596bd0d09920b61ab5da61bbdc7f5049334cf11213945d57e5ac7d055d042b7e),
        (0x0ce5d527727d6e118cc9cdc6da2e351aadfd9baa8cbdd3a76d429a695160d12c923ac9cc3baca289e193548608b82801,
         0x0606c4a02ea734cc32acd2b02bc28b99cb3e287e85a763af267492ab572e99ab3f370d275cec1da1aaa9075ff05f79be),
    )


def times2(a, b):
    return (a[0] * b[0] - a[1] * b[1]) % p, (a[0] * b[1] + a[1] * b[0]) % p


def plus2(a, b):
    return (a[0] + b[0]) % p, (a[1] + b[1]) % p


def minus2(a, b):
    return (a[0] - b[0]) % p, (a[1] - b[1]) % p


def inverse2(a):
    i = pow(a[0] * a[0] + a[1] * a[1], -1, p)
    return a[0] * i % p, -a[1] * i % p


def add(P, Q):
    """The sum of two points on a curve over Fp2. None is the point at infinity. G1 is there with imaginary parts of 0."""
    if P is None:
        return Q
    if Q is None:
        return P
    if P[0] == Q[0]:
        if P[1] != Q[1] or P[1] == (0, 0):
            return None
        square = times2(P[0], P[0])
        slope = times2((3 * square[0], 3 * square[1]), inverse2((2 * P[1][0], 2 * P[1][1])))
    else:
        slope = times2(minus2(Q[1], P[1]), inverse2(minus2(Q[0], P[0])))
    x = minus2(minus2(times2(slope, slope), P[0]), Q[0])
    return x, minus2(times2(slope, minus2(P[0], x)), P[1])


def negative(P):
    return P and (P[0], ((-P[1][0]) % p, (-P[1][1]) % p))


def multiple(k, P):
    result = None
    while k:
        if k & 1:
            result = add(result, P)
        P = add(P, P)
        k >>= 1
    return result


def root(a):
    s = pow(a, (p + 1) // 4, p)
    return s if s * s % p == a % p else None


def root2(a):
    if a[1] == 0:
        s = root(a[0])
        return (s, 0) if s is not None else (0, root(-a[0] % p))
    norm = root((a[0] * a[0] + a[1] * a[1]) % p)
    if norm is None:
        return None
    half = pow(2, -1, p)
    for sign in (norm, -norm):
        x = root((a[0] + sign) * half % p)
        if x:
            s = (x, a[1] * half * pow(x, -1, p) % p)
            if times2(s, s) == a:
                return s
    return None


def on_curve(is_second):
    """A random point on the curve, which is most likely not in the group"""
    while True:
        x = (random.randrange(p), random.randrange(p) if is_second else 0)
        if is_second:
            y = root2(plus2(times2(x, times2(x, x)), B2))
        else:
            y = root((x[0] ** 3 + B1) % p)
            y = None if y is None else (y, 0)
        if y is not None:
            return x, y


def multiples(P, many):
    """Pairs of a factor and that multiple of P. Each is one addition further than the one before."""
    k, step = random.randrange(1, r), random.randrange(1, r)
    Q, distance = multiple(k, P), multiple(step, P)
    found = []
    for _ in range(many):
        found.append((k, Q))
        Q, k = add(Q, distance), (k + step) % r
    return found + [(1, P), (r - 1, negative(P)), (0, None)]


def number(value):
    return "%0*x" % (2 * width, value)


def first(P):
    return "0" * (4 * width) if P is None else number(P[0][0]) + number(P[1][0])


def second(P):
    if P is None:
        return "0" * (8 * width)
    # Contract 8 wants the imaginary part first, the others the real part.
    order = [P[0][1], P[0][0], P[1][1], P[1][0]] if contract == 8 else [*P[0], *P[1]]
    return "".join(map(number, order))


IN_1, IN_2 = multiples(G1, 300), multiples(G2, 150)
OUT_1, OUT_2 = [on_curve(False) for _ in range(12)], [on_curve(True) for _ in range(12)]
LIMITS = [0, 1, 2, p - 1, p, p + 1, r - 1, r, r + 1, 2 * r, 2 * p, 3 * p]
LIMITS += [2**255, 2**256 - 1, 2**381, 2**384 - 1, 2**384, 2**512 - 1]


def factor():
    limits = [0, 1, 2, r - 1, r, r + 1, 2 * r, 2**256 - 1, 2**255, random.getrandbits(64), random.getrandbits(128)]
    return random.choice([random.getrandbits(256), random.randrange(r), random.choice(limits)])


def pairing():
    pairs = [(random.choice(IN_1), random.choice(IN_2)) for _ in range(random.choice([0, 1, 1, 2, 2, 2, 3, 4]))]
    if pairs and random.random() < 0.5:
        # The last pair makes up for all others, so the product is 1.
        total = sum(a[0] * b[0] for a, b in pairs[:-1]) % r
        pairs[-1] = (0, multiple(-total % r, G1)), (1, G2)
    parts = [first(a[1]) + second(b[1]) for a, b in pairs]
    if parts and random.random() < 0.12:
        # On bn254 every point of the first curve is in the group.
        is_second = contract == 8 or random.random() < 0.5
        a = random.choice(IN_1)[1] if is_second else random.choice(OUT_1)
        b = random.choice(OUT_2) if is_second else random.choice(IN_2)[1]
        parts[random.randrange(len(parts))] = first(a) + second(b)
    random.shuffle(parts)
    return "".join(parts)


def sum_of_two(inside, outside, encode):
    P = random.choice(inside)[1] if random.random() < 0.7 else random.choice(outside)
    which = random.random()
    if which < 0.15:
        Q = P
    elif which < 0.3:
        Q = negative(P)
    else:
        Q = random.choice(inside)[1] if which < 0.7 else random.choice(outside)
    return encode(P) + encode(Q)


def sum_of_many(inside, outside, encode):
    terms = []
    for _ in range(random.choice([1, 1, 2, 3, 5, 9, 17, 33])):
        P = random.choice(inside)[1] if random.random() < 0.999 else random.choice(outside)
        if terms and random.random() < 0.1:
            P = random.choice([terms[-1][0], negative(terms[-1][0])])
        terms.append((P, factor()))
    return "".join(encode(P) + "%064x" % k for P, k in terms)


def field_elements(many):
    return "".join(number(random.choice([random.randrange(p), random.randrange(p), random.choice(LIMITS[:4])])) for _ in range(many))


def kzg_cases(folder):
    cases = []
    for path in sorted(glob.glob(os.path.join(folder, "**", "data.yaml"), recursive=True)):
        with open(path) as file:
            case = dict(re.findall(r"(\w+): '0x([0-9a-f]*)'", file.read()))
        if {"commitment", "z", "y", "proof"} <= case.keys():
            cases.append(case)
    return cases or sys.exit(f"no cases in {folder}")


def evaluation(cases):
    case = random.choice(cases)
    other = random.choice(cases) if random.random() < 0.1 else case
    name = "01" + hashlib.sha256(bytes.fromhex(case["commitment"])).hexdigest()[2:]
    return name + case["z"] + case["y"] + case["commitment"] + other["proof"]


def damaged(text):
    if not text:
        return random.choice(["", "00", "0" * 64])
    which, size = random.random(), 64 if contract in (8, 10) else 128
    if which < 0.45:
        data, bit = bytearray.fromhex(text), random.randrange(len(text) * 4)
        data[bit // 8] ^= 1 << (bit % 8)
        return data.hex()
    if which < 0.8:
        at = random.randrange(max(1, len(text) // size)) * size
        value = random.choice(LIMITS)
        if random.random() < 0.3:
            value = int(text[at : at + size], 16) + p
        return text[:at] + "%0*x" % (size, value % (1 << (4 * size))) + text[at + size :]
    if which < 0.9:
        parts = [text[i : i + size] for i in range(0, len(text), size)]
        i, j = random.randrange(len(parts)), random.randrange(len(parts))
        parts[i], parts[j] = parts[j], parts[i]
        return "".join(parts)
    if which < 0.95:
        return text[: 2 * random.randrange(len(text) // 2)]
    return text + random.choice(["00", "0" * 64, text[:size]])


cases = kzg_cases(sys.argv[4]) if contract == 10 else []
makers = {
    8: pairing, 10: lambda: evaluation(cases), 11: lambda: sum_of_two(IN_1, OUT_1, first),
    12: lambda: sum_of_many(IN_1, OUT_1, first), 13: lambda: sum_of_two(IN_2, OUT_2, second),
    14: lambda: sum_of_many(IN_2, OUT_2, second), 15: pairing, 16: lambda: field_elements(1), 17: lambda: field_elements(2),
}
if contract not in makers:
    sys.exit("CONTRACT is 8, 10, or 11 to 17")
for _ in range(count):
    line = makers[contract]()
    print(damaged(line) if random.random() < 0.35 else line)
