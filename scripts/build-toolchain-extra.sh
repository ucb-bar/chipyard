#!/usr/bin/env bash

# exit script if any command fails
set -e
set -o pipefail

RDIR=$(git rev-parse --show-toplevel)

# get helpful utilities
source $RDIR/scripts/utils.sh

common_setup

# Allow user to override MAKE
[ -n "${MAKE:+x}" ] || MAKE=$(command -v gnumake || command -v gmake || command -v make)
readonly MAKE

usage() {
    echo "usage: ${0} [OPTIONS] [riscv-tools]"
    echo ""
    echo "Installation Types"
    echo "   riscv-tools: if set, builds the riscv toolchain (this is also the default)"
    echo ""
    echo "Options"
    echo "   --prefix -p PREFIX    : Install destination."
    echo "   --clean-after-install : Run make clean in calls to module_make and module_build"
    echo "   --only COMPONENT      : Build only COMPONENT (repeatable). One of:"
    echo "                           ${ALL_COMPONENTS[*]}"
    echo "   --no-init             : Do not initialize submodules (they must already be checked out)"
    echo "   --help -h             : Display this message"
    exit "$1"
}

TOOLCHAIN="riscv-tools"
ALL_COMPONENTS=(spike pk riscv-tests espresso libgloss libgemmini dramsim2 uart-tsi spike-devices)
ONLY_COMPONENTS=()
CLEANAFTERINSTALL=""
RISCV=""
FORCE=false

# getopts does not support long options, and is inflexible
while [ "$1" != "" ];
do
    case $1 in
        -h | -H | --help | help )
            usage 3 ;;
        -p | --prefix )
            shift
            RISCV=$(realpath $1) ;;
        --clean-after-install )
            CLEANAFTERINSTALL="true" ;;
        --only )
            shift
            [[ " ${ALL_COMPONENTS[*]} " == *" $1 "* ]] || { error "unknown component $1"; usage 1; }
            ONLY_COMPONENTS+=("$1") ;;
        --no-init )
            # read by module_prepare in build-util.sh
            export CY_SKIP_SUBMODULE_INIT=1 ;;
        riscv-tools )
            TOOLCHAIN=$1 ;;
        * )
            error "invalid option $1"
            usage 1 ;;
    esac
    shift
done

if [ -z "$RISCV" ] ; then
    error "ERROR: Prefix not given. If conda is sourced, do you mean $CONDA_PREFIX/$TOOLCHAIN?"
fi

XLEN=64

echo "Installing extra toolchain utilities/tests to $RISCV"

# install risc-v tools
export RISCV="$RISCV"

cd "${RDIR}"

SRCDIR="$(pwd)/toolchains/${TOOLCHAIN}"
[ -d "${SRCDIR}" ] || die "unsupported toolchain: ${TOOLCHAIN}"
. ./scripts/build-util.sh

# submodule_init PATH...: initialize superproject submodules unless --no-init
submodule_init() {
    if [ -z "${CY_SKIP_SUBMODULE_INIT:-}" ]; then
        git submodule update --init "$@"
    fi
}

build_spike() {
echo '==>  Installing Spike'
# disable boost explicitly for https://github.com/riscv-software-src/riscv-isa-sim/issues/834
# since we don't have it in our requirements
module_all riscv-isa-sim --prefix="${RISCV}" --with-boost=no --with-boost-asio=no --with-boost-regex=no
# build static libfesvr library for linking into firesim driver (or others)
echo '==>  Installing libfesvr static library'
OLDCLEANAFTERINSTALL=$CLEANAFTERINSTALL
CLEANAFTERINSTALL=""
module_make riscv-isa-sim libfesvr.a
cp -p "${SRCDIR}/riscv-isa-sim/build/libfesvr.a" "${RISCV}/lib/"
CLEANAFTERINSTALL=$OLDCLEANAFTERINSTALL
}

build_pk() {
echo '==>  Installing Proxy Kernel'
CC= CXX= module_all riscv-pk --prefix="${RISCV}" --host=riscv${XLEN}-unknown-elf --with-arch=rv64gc_zifencei
}

build_riscv_tests() {
echo '==>  Installing RISC-V tests'
# to be compatible with multi-lib toolchain
RISCV_TESTS_BASE_BMARKS="median qsort rsort towers vvadd memcpy multiply mm dhrystone spmv mt-vvadd mt-matmul mt-memcpy pmp"
RISCV_TESTS_VECTOR_BMARKS="vec-memcpy vec-daxpy vec-sgemm vec-strcmp"
RISCV_TESTS_BASE_BMARKS_ESCAPED="${RISCV_TESTS_BASE_BMARKS// /\\ }"
RISCV_TESTS_MAKEFLAGS="${MAKEFLAGS} bmarks=${RISCV_TESTS_BASE_BMARKS_ESCAPED}"
if [ "${XLEN}" = 32 ]; then
    RISCV_TESTS_ABI=ilp32d
else
    RISCV_TESTS_ABI=lp64d
fi
RISCV_TESTS_GCC_COMMON="-DPREALLOCATE=1 -mcmodel=medany -static -std=gnu99 -O2 -ffast-math -fno-common -fno-builtin-printf -fno-tree-loop-distribute-patterns -Wno-implicit-int -Wno-implicit-function-declaration -mabi=${RISCV_TESTS_ABI}"
RISCV_TESTS_BUILD_DIR="${SRCDIR}/riscv-tests/build/benchmarks"
RISCV_TESTS_SOURCE_DIR="${SRCDIR}/riscv-tests/benchmarks"
RISCV_TESTS_PREFIX="${RISCV}/bin/riscv${XLEN}-unknown-elf-"
RISCV_TESTS_INSTALL_DIR="${RISCV}/riscv${XLEN}-unknown-elf/share/riscv-tests/benchmarks"

RISCV_TESTS_GCC_OPTS="${RISCV_TESTS_GCC_COMMON} -march=rv${XLEN}gc"
MAKEFLAGS="${RISCV_TESTS_MAKEFLAGS}" \
    module_all riscv-tests --prefix="${RISCV}/riscv${XLEN}-unknown-elf" --with-xlen=${XLEN}

RISCV_TESTS_BASE_TARGETS=""
for bmark in ${RISCV_TESTS_BASE_BMARKS}; do
    RISCV_TESTS_BASE_TARGETS="${RISCV_TESTS_BASE_TARGETS} ${bmark}.riscv"
done
RISCV_TESTS_VECTOR_TARGETS=""
for bmark in ${RISCV_TESTS_VECTOR_BMARKS}; do
    RISCV_TESTS_VECTOR_TARGETS="${RISCV_TESTS_VECTOR_TARGETS} ${bmark}.riscv"
done

# RISCV_GCC_OPTS is passed only to the benchmark sub-makes; the ISA tests use
# their own per-test compiler options.
module_run riscv-tests "${MAKE}" -C build/benchmarks -f "${RISCV_TESTS_SOURCE_DIR}/Makefile" -B \
    src_dir="${RISCV_TESTS_SOURCE_DIR}" XLEN=${XLEN} \
    RISCV_PREFIX="${RISCV_TESTS_PREFIX}" \
    RISCV_GCC_OPTS="${RISCV_TESTS_GCC_OPTS}" \
    ${RISCV_TESTS_BASE_TARGETS}
install -d "${RISCV_TESTS_INSTALL_DIR}"
install -p -m 644 "${RISCV_TESTS_BUILD_DIR}"/*.riscv "${RISCV_TESTS_INSTALL_DIR}"
module_run riscv-tests "${MAKE}" -C build/benchmarks -f "${RISCV_TESTS_SOURCE_DIR}/Makefile" -B \
    src_dir="${RISCV_TESTS_SOURCE_DIR}" XLEN=${XLEN} \
    RISCV_PREFIX="${RISCV_TESTS_PREFIX}" \
    RISCV_GCC_OPTS="${RISCV_TESTS_GCC_COMMON} -march=rv${XLEN}gcv" \
    ${RISCV_TESTS_VECTOR_TARGETS}
install -p -m 644 "${RISCV_TESTS_BUILD_DIR}"/*.riscv "${RISCV_TESTS_INSTALL_DIR}"
}

build_espresso() {
echo '==> Installing espresso logic minimizer'
(
    cd $RDIR
    submodule_init --checkout generators/constellation
    cd generators/constellation
    scripts/install-espresso.sh $RISCV
)
}

# Common tools (not in any particular toolchain dir)

build_libgloss() {
echo '==>  Installing libgloss'
cd $RDIR
CC= CXX= SRCDIR="$(pwd)/toolchains" module_all libgloss --prefix="${RISCV}/riscv${XLEN}-unknown-elf" --host=riscv${XLEN}-unknown-elf --enable-multilib=yes
}

build_libgemmini() {
cd $RDIR
if [ $TOOLCHAIN == "riscv-tools" ]; then
    echo '==> Installing gemmini spike extensions'
    submodule_init generators/gemmini
    cd generators/gemmini
    git submodule update --init software/libgemmini
    make -C $RDIR/generators/gemmini/software/libgemmini install
fi
}

build_dramsim2() {
echo '==>  Installing DRAMSim2 Shared Library'
cd $RDIR
submodule_init tools/DRAMSim2
cd tools/DRAMSim2
make clean
make libdramsim.so
cp libdramsim.so $RISCV/lib/
}

build_uart_tsi() {
echo '==>  Installing uart_tsi bringup utility'
cd $RDIR
submodule_init generators/testchipip
cd generators/testchipip/uart_tsi
make
cp uart_tsi $RISCV/bin
}

build_spike_devices() {
echo '==>  Installing spike-devices'
cd $RDIR
submodule_init toolchains/riscv-tools/riscv-spike-devices
cd toolchains/riscv-tools/riscv-spike-devices
make install
}

# Components run in this order (libgemmini and spike-devices need Spike installed).
[ ${#ONLY_COMPONENTS[@]} -gt 0 ] || ONLY_COMPONENTS=("${ALL_COMPONENTS[@]}")
for component in "${ALL_COMPONENTS[@]}"; do
    if [[ " ${ONLY_COMPONENTS[*]} " == *" $component "* ]]; then
        cd "$RDIR"
        "build_${component//-/_}"
    fi
done

echo "Extra Toolchain Utilities/Tests Build Complete!"
