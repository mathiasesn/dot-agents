"""Prints the milliseconds for 20 lookups in 2,000 words."""
import random
import time

from words.suggest import suggest

rng = random.Random(7)
words = ["".join(rng.choice("abcdefgh") for _ in range(rng.randint(4, 14))) for _ in range(2000)]
queries = rng.sample(words, 20)
start = time.perf_counter()
for q in queries:
    suggest(q[1:], words)
print(round((time.perf_counter() - start) * 1000))
