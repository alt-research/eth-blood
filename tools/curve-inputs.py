#!/usr/bin/env python3
"""Makes inputs for the precompiled contracts on curves, to compare two implementations.

    tools/curve-inputs.py CONTRACT COUNT SEED [KZG_CASES] > inputs
    contracts answer CONTRACT inputs > answers
    tools/curve-inputs.py 10 COUNT SEED answers > right-answers

CONTRACT is 1 (who signed a hash, on secp256k1), 6, 7 or 8 (sums, multiples and the pairing on bn254), 10 (KZG point
evaluation), 11 to 17 (BLS12-381) or 256 (signatures on P-256). Each line is an input in hex. The same arguments always give the same lines. `contracts` is
`apps/contracts`, built. Another implementation has to give the same answers for the same lines, and so has the EVM's own
plain code for 1, 6, 7 and 256, which answers with `contracts plain`.

The inputs for contract 10 are proofs for polynomials up to degree 2, and what is wrong in many ways. How each was made says what the
right answer is, so `answers` writes that, line by line, and nothing else is needed to check a program. With KZG_CASES, the folder of the
consensus specs' tests for `verify_kzg_proof`, they are those cases instead, partly damaged.

The points are random multiples of the generators, which are easy to make without any library: sums, equal and opposite
points, pairings with the product 1, the point at infinity, and now and then a point outside the group. Most signatures are
right, some with a sum at infinity or an x above the order. About a third of the inputs is then damaged: a bit is turned, a
number is put in that is too large or close to a limit, two numbers trade places, or the end is missing.
"""
import glob
import hashlib
import itertools
import os
import random
import re
import sys

if len(sys.argv) < 4:
    sys.exit(__doc__)
contract, count = int(sys.argv[1]), int(sys.argv[2])
random.seed(int(sys.argv[3]) * 100 + contract)
cases_at = sys.argv[4] if len(sys.argv) > 4 else None

# All primes leave 3 if divided by 4, so a root is a power. A number of the field Fp2 is a pair: the real part first. The
# curves are y^2 = x^3 + A*x + B1 and, over Fp2, y^2 = x^3 + B2.
A = 0
if contract == 256:
    p = 2**256 - 2**224 + 2**192 + 2**96 - 1
    r = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
    A, B1, width = -3, 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b, 32
    G1 = (
        (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296, 0),
        (0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5, 0),
    )
elif contract == 1:
    p = 2**256 - 2**32 - 977
    r = 0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141
    B1, width = 7, 32
    G1 = (
        (0x79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798, 0),
        (0x483ada7726a3c4655da4fbfc0e1108a8fd17b448a68554199c47d08ffb10d4b8, 0),
    )
elif contract < 10:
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
        slope = times2((3 * square[0] + A, 3 * square[1]), inverse2((2 * P[1][0], 2 * P[1][1])))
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
            y = root((x[0] ** 3 + A * x[0] + B1) % p)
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


has_second = contract == 8 or 10 < contract < 256
IN_1, IN_2 = multiples(G1, 300 if has_second else 3000), multiples(G2, 150) if has_second else []
OUT_1, OUT_2 = [on_curve(False) for _ in range(12)], [on_curve(True) for _ in range(12)] if has_second else []
LIMITS = [0, 1, 2, p - 1, p, p + 1, r - 1, r, r + 1, 2 * r, 2 * p, 3 * p]
LIMITS += [2**255, 2**256 - 1, 2**381, 2**384 - 1, 2**384, 2**512 - 1]


def factor():
    limits = [0, 1, 2, r - 1, r, r + 1, 2 * r, 2**256 - 1, 2**255, random.getrandbits(64), random.getrandbits(128)]
    return random.choice([random.getrandbits(256), random.randrange(r), random.choice(limits)])


# What LAMBDA times a point of bn254 is takes one product, so a fast multiplication takes factors apart as a + b*LAMBDA.
LAMBDA, SHORT = 0xb3c4d79d41a917585bfc41088d8daaa78b17ea66b99c90dd, 0x89d3256894d213e3
LONG = r // LAMBDA


def point_and_factor():
    k = factor()
    if random.random() < 0.3:
        parts = [0, 1, SHORT, LONG, SHORT * LONG, 2**127, 2**128, random.getrandbits(8), random.getrandbits(127)]
        k = random.choice(parts) + random.choice(parts) * LAMBDA + random.choice([0, 0, 1, -1])
        k = (random.choice([k, -k]) + random.choice([0, r, 2 * r])) % 2**256
    return first(random.choice(IN_1)[1] if random.random() < 0.9 else random.choice(OUT_1)) + "%064x" % k


def above_the_order():
    """A point whose x isn't below the order"""
    while True:
        x = random.choice([r + random.randrange(1, 1000), p - random.randrange(1, 1000), random.randrange(r + 1, p)])
        y = root((x**3 + A * x + B1) % p)
        if y is not None:
            return (x, 0), (random.choice([y, p - y]), 0)


def signature():
    """Hash, the signature's two numbers and the key. The point u*G + v*Q has to have the first number as its x."""
    d, Q = random.choice(IN_1[:-1])
    which = random.random()
    limits = [1, 2, 3, 127, 128, r - 1, r - 2, d, r - d, random.getrandbits(64) + 1, random.randrange(1, r)]
    u, v = random.choice(limits + [0]) % r, random.choice(limits) % r or 1
    if which < 0.6:
        k, R = random.choice(IN_1[:-1])
        one = R[0][0] % r
        # u*G + v*Q is k*G.
        u = random.randrange(r)
        v = (k - u) * pow(d, -1, r) % r or 1
    elif which < 0.75:
        R = multiple((u + v * d) % r, G1)
        one = R[0][0] % r if R else random.randrange(1, r)
    elif which < 0.85:
        one, u = random.choice([random.randrange(1, r), Q[0][0] % r, 1, r - 1]), -v * d % r
    elif which < 0.95:
        R = above_the_order()
        Q = multiple(pow(v, -1, r), add(R, multiple(-u % r, G1))) or G1
        one = random.choice([R[0][0] - r, R[0][0] - r, R[0][0]])
    else:
        one, Q = random.randrange(1, r), random.choice(OUT_1)
    two = one * pow(v, -1, r) % r
    digest = u * two % r
    if digest + r < 2**256 and random.random() < 0.5:
        digest += r
    return "%064x" % digest + "%064x" % one + "%064x" % two + first(Q)


# What this times a point of secp256k1 is takes one product too.
TURN = 0x5363ad4cc05c30e0a5261c028812645a122e22ea20816678df02967c1b23bd72


def recovery():
    """Hash, v and the signature's two numbers. The signer's key is (s*R - hash*G) / r, where R is the point with the x r."""
    k, R = random.choice(IN_1[:-1])
    one = R[0][0] % r
    which = random.random()
    digest, two = random.getrandbits(256), random.randrange(1, r)
    if which < 0.4:
        # The key is u*G + v*R, with factors that are hard to split.
        parts = [0, 1, 2, 127, 128, 2**127, 2**128 - 1, 2**128, random.getrandbits(8), random.getrandbits(128)]
        u, v = ((random.choice(parts) + random.choice(parts) * random.choice([0, 1, TURN, 2**128])) * random.choice([1, -1]) for _ in "uv")
        digest, two = -u * one % r, v * one % r
    elif which < 0.5:
        # u*G and v*R are opposite points, so there is no key, or they are the same one.
        two = digest * pow(k, -1, r) * random.choice([1, 1, -1]) % r
    elif which < 0.6:
        one, digest = random.randrange(1, r), random.choice(LIMITS) % 2**256
    if digest + r < 2**256 and random.random() < 0.5:
        digest += r
    return "%064x" % digest + "%064x" % (27 + (R[1][0] & 1 if random.random() < 0.9 else random.getrandbits(1))) + "%064x" % one + "%064x" % two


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


def short(P):
    """The 48 bytes of a point as the KZG functions have them: x, and three bits for the form, for infinity and for the larger y"""
    if P is None:
        return b"\xc0" + bytes(47)
    return (P[0][0] | 1 << 383 | (P[1][0] > p // 2) << 381).to_bytes(48, "big")


def long(text):
    """The point behind such bytes"""
    value = int(text, 16)
    x = value % 2**381
    y = root(x**3 + 4)
    return (x, 0), (y if (y > p // 2) == bool(value >> 381 & 1) else p - y, 0)


# The generator times the secret of Ethereum's ceremony, and times its square, from the trusted setup
S_1 = "ad3eb50121139aa34db1d545093ac9374ab7bca2c0f3bf28e27c8dcd8fc7cb42d25926fc0c97b336e9f0fb35e5a04c81"
S_2 = "8029c8ce0d2dce761a7f29c2df2290850c85bdfaec2955626d7acc8864aeb01fe16c9e156863dc63b6c22553910e27c1"


def proofs():
    """One right proof, and what is wrong in many ways, each with whether it is right"""
    a, b, c, z = (random.choice([0, 0, 1, r - 1] + [random.randrange(r)] * 4) for _ in range(4))
    y = (a + b * z + c * z * z) % r
    s_1, s_2 = long(S_1), long(S_2)
    commitment = add(add(multiple(a, G1), multiple(b, s_1)), multiple(c, s_2))
    proof = add(multiple((b + c * z) % r, G1), multiple(c, s_1))

    def line(z=z, y=y, commitment=short(commitment), proof=short(proof)):
        return (b"\1" + hashlib.sha256(commitment).digest()[1:]).hex() + "%064x%064x" % (z, y) + commitment.hex() + proof.hex()

    def with_bit(data, bits):
        i = random.choice(bits)
        return (int.from_bytes(data, "big") ^ 1 << i).to_bytes(len(data), "big")

    yield line(), True
    yield line(y=(y + 1) % r), False
    # The proof for the same value everywhere is the point at infinity, and that holds everywhere.
    yield line(z=(z + 1) % r), proof is None
    yield line(proof=short(add(proof, G1))), False
    yield line(commitment=short(add(commitment, G1))), False
    yield line(proof=short(negative(proof))), proof is None
    yield line(commitment=short(negative(commitment)), proof=short(negative(proof))), y == 0
    if y + r < 2**256:
        yield line(y=y + r), False
    if z + r < 2**256:
        yield line(z=z + r), False
    # Points outside the group, and one of order 3: a pairing takes no notice of these, so only a check of the group does.
    three = (0, 0), (2, 0)
    for more in (random.choice(OUT_1), three, negative(three)):
        yield line(proof=short(add(proof, more))), False
        yield line(commitment=short(add(commitment, more))), False
    # A turned bit gives another point, and another x hardly ever is one in the group. That of the sign turns infinity into nothing.
    yield line(proof=with_bit(short(proof), range(384))), False
    yield line(commitment=with_bit(short(commitment), range(384))), False
    name = line()
    yield with_bit(bytes.fromhex(name[:64]), range(256)).hex() + name[64:], False
    for what in ("proof", "commitment"):
        point = {"proof": proof, "commitment": commitment}[what]
        if point and point[0][0] + p < 2**381:
            yield line(**{what: (int.from_bytes(short(point), "big") + p).to_bytes(48, "big")}), False
        yield line(**{what: b"\xe0" + bytes(47)}), False
        yield line(**{what: b"\xc0" + bytes(46) + b"\1"}), False
        yield line(**{what: bytes([short(point)[0] & 0x7F]) + short(point)[1:]}), False
    yield name[:-2], False
    yield name + "00", False


def damaged(text):
    if not text:
        return random.choice(["", "00", "0" * 64])
    which, size = random.random(), 128 if 10 < contract < 256 else 64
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


if contract == 10 and cases_at in (None, "answers"):
    # What the contract gives for a right proof: the size of a blob, and the order of the groups
    says = "50000 %064x%064x" % (4096, r)
    done = 0
    while done < count:
        for line, is_right in itertools.islice(proofs(), count - done):
            print(line if cases_at is None else says if is_right else "fails, 0 left")
            done += 1
    sys.exit()

cases = kzg_cases(cases_at) if contract == 10 else []
makers = {
    1: recovery,
    6: lambda: sum_of_two(IN_1, OUT_1, first), 7: point_and_factor, 256: signature,
    8: pairing, 10: lambda: evaluation(cases), 11: lambda: sum_of_two(IN_1, OUT_1, first),
    12: lambda: sum_of_many(IN_1, OUT_1, first), 13: lambda: sum_of_two(IN_2, OUT_2, second),
    14: lambda: sum_of_many(IN_2, OUT_2, second), 15: pairing, 16: lambda: field_elements(1), 17: lambda: field_elements(2),
}
if contract not in makers:
    sys.exit("CONTRACT is 1, 6, 7, 8, 10, 11 to 17, or 256")
for _ in range(count):
    line = makers[contract]()
    print(damaged(line) if random.random() < 0.35 else line)
