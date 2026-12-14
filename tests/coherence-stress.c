// Multi-hart cache-coherence stress test.
//
// Built for the clustered hierarchy (L1 per core -> L2 per cluster -> shared L3), but it runs
// on any 4-hart system. Harts in different clusters share data, so the L3 has to probe a
// cluster's L2 (and the L2 its L1s) to get the latest copy. That exercises the mid-level
// cache probe path (SinkB / ProbeAck) added for the cluster L2.
//
// Phases:
//   1. AMO counter      - every hart amoadd's a shared counter
//   2. Spinlock         - non-atomic read-modify-write of shared data under an amoswap lock
//   3. Stripe rotation  - each hart writes its stripe, then reads and checks every other stripe
//   4. False sharing    - harts write different words of the same cache lines
//   5. Ping-pong        - two harts in different clusters hand a token back and forth
//
// Exit code 0 = pass, otherwise the failing phase number (1..5).

#include <riscv-pk/encoding.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>

#define N_CORES     4
#define AMO_ITERS   2000
#define LOCK_ITERS  500
#define STRIPE_WORDS (64 * 1024 / 8)   // 64 KiB per hart, larger than the 32 KiB L1D
#define ROUNDS      2
#define FS_LINES    64
#define PINGPONG    200

static volatile uint64_t amo_counter;
static volatile int lock_word;
static volatile uint64_t locked_data[8];
static uint64_t stripes[N_CORES][STRIPE_WORDS] __attribute__((aligned(64)));
static volatile uint64_t false_shared[FS_LINES][8] __attribute__((aligned(64)));
static volatile uint64_t token __attribute__((aligned(64)));
static volatile int errors[N_CORES];

static void __attribute__((noinline)) barrier(void)
{
  static volatile int sense;
  static volatile int count;
  static __thread int threadsense;

  __sync_synchronize();
  threadsense = !threadsense;
  if (__sync_fetch_and_add(&count, 1) == N_CORES - 1) {
    count = 0;
    sense = threadsense;
  } else {
    while (sense != threadsense)
      ;
  }
  __sync_synchronize();
}

static void lock(void)
{
  int old;
  do {
    while (lock_word)
      ;
    asm volatile("amoswap.w.aq %0, %1, (%2)" : "=r"(old) : "r"(1), "r"(&lock_word) : "memory");
  } while (old);
}

static void unlock(void)
{
  asm volatile("amoswap.w.rl zero, zero, (%0)" :: "r"(&lock_word) : "memory");
}

static inline uint64_t pattern(int hart, int round, size_t i)
{
  return ((uint64_t)hart << 56) ^ ((uint64_t)round << 48) ^ (i * 0x9E3779B97F4A7C15ull);
}

void __main(void)
{
  size_t me = read_csr(mhartid);
  if (me >= N_CORES)
    while (1)
      ;

  // Phase 1: AMO counter
  for (int i = 0; i < AMO_ITERS; i++)
    __sync_fetch_and_add(&amo_counter, 1);
  barrier();
  if (me == 0 && amo_counter != (uint64_t)N_CORES * AMO_ITERS)
    errors[0] |= 1 << 1;
  barrier();

  // Phase 2: non-atomic increments under an amoswap spinlock
  for (int i = 0; i < LOCK_ITERS; i++) {
    lock();
    for (int w = 0; w < 8; w++)
      locked_data[w] = locked_data[w] + 1;
    unlock();
  }
  barrier();
  if (me == 0)
    for (int w = 0; w < 8; w++)
      if (locked_data[w] != (uint64_t)N_CORES * LOCK_ITERS)
        errors[0] |= 1 << 2;
  barrier();

  // Phase 3: write own stripe, check everyone's stripe (dirty data lives in other clusters)
  for (int r = 0; r < ROUNDS; r++) {
    for (size_t i = 0; i < STRIPE_WORDS; i++)
      stripes[me][i] = pattern(me, r, i);
    barrier();
    for (int k = 1; k < N_CORES; k++) {
      int other = (me + k) % N_CORES;
      for (size_t i = 0; i < STRIPE_WORDS; i++)
        if (stripes[other][i] != pattern(other, r, i)) {
          errors[me] |= 1 << 3;
          break;
        }
    }
    barrier();
  }

  // Phase 4: false sharing - each hart owns word [me] (and [me+4]) of every line
  for (int r = 0; r < 20; r++)
    for (int l = 0; l < FS_LINES; l++) {
      false_shared[l][me] += 1;
      false_shared[l][me + N_CORES] += 2;
    }
  barrier();
  if (me == 0)
    for (int l = 0; l < FS_LINES; l++)
      for (int h = 0; h < N_CORES; h++)
        if (false_shared[l][h] != 20 || false_shared[l][h + N_CORES] != 40)
          errors[0] |= 1 << 4;
  barrier();

  // Phase 5: ping-pong between hart 0 (cluster 0) and hart N_CORES-1 (last cluster)
  if (me == 0 || me == N_CORES - 1) {
    uint64_t mine = (me == 0) ? 0 : 1;
    for (int i = 0; i < PINGPONG; i++) {
      while ((token & 1) != mine)
        ;
      token = token + 1;
      __sync_synchronize();
    }
  }
  barrier();
  if (me == 0 && token != 2 * PINGPONG)
    errors[0] |= 1 << 5;
  barrier();

  if (me == 0) {
    int e = 0;
    for (int h = 0; h < N_CORES; h++)
      e |= errors[h];
    if (e) {
      int first = 0;
      while (!(e & (1 << first)))
        first++;
      printf("coherence-stress: FAIL (error mask 0x%x, first failing phase %d)\n", e, first);
      exit(first);
    }
    printf("coherence-stress: PASS (%d harts)\n", N_CORES);
    exit(0);
  }
  while (1)
    ;
}

int main(void)
{
  __main();
  return 0;
}
