// Shuttle late-ALU / mem-ALU deadlock (needs retireWidth >= 3). In each alignment, a store's
// data-array write stalls the X packet's load in EX one cycle behind the Y packet, whose lane-2
// c.add is a latealu op; X's lane-2 c.addi (imm 18 = x18 = lane 0's rd) is a memalu op. Without
// the fix, X's c.addi loses mem_alus(1) to Y's c.add, retires without data and s5 stays busy.
#include <stdint.h>
#include <stdio.h>

static volatile uint64_t buf[8] __attribute__((aligned(64)));

int main(void) {
  buf[1] = buf[2] = buf[3] = 1;  // line into the L1D
  register volatile uint64_t *base asm("a1") = buf;
  asm volatile(
      ".option push\n.option rvc\n"
      "li t4, 123456789\n li s7, 1\n"
      "fence\n"
      ".rept 0\n"
      "c.nop\n"
      ".endr\n"
      "sd   t4, 16(a1)\n"
      "ld   t6, 24(a1)\n"
      "ld   a0, 8(a1)\n"
      "c.mv s5, s7\n"
      "c.add s6, a0\n"
      "addi s2, s5, 16\n"
      "ld   s4, 16(a1)\n"
      "c.addi s5, 18\n"
      "add  a3, s5, s5\n"
      "fence\n"
      ".rept 1\n"
      "c.nop\n"
      ".endr\n"
      "sd   t4, 16(a1)\n"
      "ld   t6, 24(a1)\n"
      "ld   a0, 8(a1)\n"
      "c.mv s5, s7\n"
      "c.add s6, a0\n"
      "addi s2, s5, 16\n"
      "ld   s4, 16(a1)\n"
      "c.addi s5, 18\n"
      "add  a3, s5, s5\n"
      "fence\n"
      ".rept 2\n"
      "c.nop\n"
      ".endr\n"
      "sd   t4, 16(a1)\n"
      "ld   t6, 24(a1)\n"
      "ld   a0, 8(a1)\n"
      "c.mv s5, s7\n"
      "c.add s6, a0\n"
      "addi s2, s5, 16\n"
      "ld   s4, 16(a1)\n"
      "c.addi s5, 18\n"
      "add  a3, s5, s5\n"
      "fence\n"
      ".rept 3\n"
      "c.nop\n"
      ".endr\n"
      "sd   t4, 16(a1)\n"
      "ld   t6, 24(a1)\n"
      "ld   a0, 8(a1)\n"
      "c.mv s5, s7\n"
      "c.add s6, a0\n"
      "addi s2, s5, 16\n"
      "ld   s4, 16(a1)\n"
      "c.addi s5, 18\n"
      "add  a3, s5, s5\n"
      ".option pop\n"
      : "+r"(base)
      :
      : "t4", "t6", "a0", "a3", "s2", "s4", "s5", "s6", "s7", "memory");
  printf("latealu-deadlock passed\n");
  return 0;
}
