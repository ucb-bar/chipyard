# See LICENSE for license details.

CHIPYARD_STAGING_DIR := $(chipyard_dir)/sims/firesim-staging

# Keep legacy FIRRTL and native CHIRRTL elaboration caches separate.
firechip_src = $(if $(filter circt,$(GOLDENGATE_COMPILER)),generated-src-circt,generated-src)
firechip_fir = $(long_name)$(if $(filter circt,$(GOLDENGATE_COMPILER)),,.sfc).fir

# target scala directories to copy into midas. used by TARGET_COPY_TO_MIDAS_SCALA_DIRS
TARGET_COPY_TO_MIDAS_SCALA_DIRS := \
	$(addprefix $(chipyard_dir)/generators/firechip/,bridgeinterfaces goldengateimplementations)

# this rule always is run, but may not update the timestamp of the targets (depending on what the Chipyard make does).
# if that is the case (Chipyard make doesn't update it's outputs), then downstream rules *should* be skipped.
# all other chipyard collateral is located in chipyard's generated sources area.
$(FIRRTL_FILE) $(ANNO_FILE) &: SHELL := /usr/bin/env bash # needed for running source in recipe
$(FIRRTL_FILE) $(ANNO_FILE) &: firesim_target_symlink_hook
	@mkdir -p $(@D)
	# The native compiler and Scala frontend have independent inputs. Bootstrap
	# under the manager environment while the frontend sources Chipyard's env;
	# the supervisor joins both and propagates either failure before publication.
	$(if $(filter circt,$(GOLDENGATE_COMPILER)),$(goldengate_circt_frontend_prefix)) \
		/usr/bin/env bash -c 'source "$$1/env.sh" && shift && make "$$@"' \
		firesim-chipyard "$(chipyard_dir)" -C "$(CHIPYARD_STAGING_DIR)" \
			SBT_PROJECT=$(TARGET_SBT_PROJECT) \
			MODEL=$(DESIGN) \
			MODEL_PACKAGE=$(DESIGN_PACKAGE) \
			VLOG_MODEL=$(DESIGN) \
			CONFIG=$(TARGET_CONFIG) \
			CONFIG_PACKAGE=$(TARGET_CONFIG_PACKAGE) \
			GENERATOR_PACKAGE=chipyard \
			generated_src_name=$(firechip_src) \
			EXTRA_CHISEL_OPTIONS=$(if $(filter circt,$(GOLDENGATE_COMPILER)),,--emit-legacy-sfc) \
			TB=unused \
			TOP=unused
	# $(long_name) must be same as Chipyard
	ln -sf $(CHIPYARD_STAGING_DIR)/$(firechip_src)/$(long_name)/$(firechip_fir) $(FIRRTL_FILE)
	ln -sf $(CHIPYARD_STAGING_DIR)/$(firechip_src)/$(long_name)/$(long_name).anno.json $(ANNO_FILE)
	# .d needed to run metasim CI tests
	ln -sf $(CHIPYARD_STAGING_DIR)/$(firechip_src)/$(long_name)/$(long_name).d $(GENERATED_DIR)/$(long_name).d

#######################################
# Setup Extra Verilator Compile Flags #
#######################################

## default flags added for cva6
CVA6_VERILATOR_FLAGS = \
	--unroll-count 256 \
	-Werror-PINMISSING \
	-Werror-IMPLICIT \
	-Wno-fatal \
	-Wno-PINCONNECTEMPTY \
	-Wno-ASSIGNDLY \
	-Wno-DECLFILENAME \
	-Wno-UNUSED \
	-Wno-UNOPTFLAT \
	-Wno-BLKANDNBLK \
	-Wno-style \
	-Wall

# normal flags used for midas builds (that are incompatible with cva6)
DEFAULT_MIDAS_VERILATOR_FLAGS = \
	--assert

# here to make verilator happy; prevents: 
# "Operator DIV expects 16 bits on the RHS, but RHS's CONST '5'h10' generates 5 bits." err -- known issue, see: 
# generators/gemmini/src/main/scala/gemmini/LoadController.scala:117
# generators/gemmini/src/main/scala/gemmini/LoopConv.scala:474
GEMMINI_VERILATOR_FLAGS = \
	$(DEFAULT_MIDAS_VERILATOR_FLAGS) \
	-Wno-WIDTHEXPAND

# Saturn/Shuttle vector configs can emit unsigned comparisons that Verilator
# treats as fatal under the FireSim verilator backend.
SHUTTLE_VECTOR_VERILATOR_FLAGS = \
	$(DEFAULT_MIDAS_VERILATOR_FLAGS) \
	-Wno-UNSIGNED

# AJG: this must be evaluated after verilog generation to work (hence the =)
EXTRA_VERILATOR_FLAGS = \
	$(shell \
		if grep -iq "module.*cva6" $(simulator_verilog); then \
			echo "$(CVA6_VERILATOR_FLAGS)"; \
		elif echo "$(TARGET_CONFIG)" | grep -Eiq "Gemmini"; then \
			echo "$(GEMMINI_VERILATOR_FLAGS)"; \
		elif grep -iq "module.*gemmini" $(simulator_verilog); then \
			echo "$(GEMMINI_VERILATOR_FLAGS)"; \
		elif echo "$(TARGET_CONFIG)" | grep -Eiq "Shuttle"; then \
			echo "$(SHUTTLE_VECTOR_VERILATOR_FLAGS)"; \
		elif grep -Eiq "module.*shuttle.*vector|shuttle_tile.*vector_unit|vector_unit\.vu" $(simulator_verilog); then \
			echo "$(SHUTTLE_VECTOR_VERILATOR_FLAGS)"; \
		else \
			echo "$(DEFAULT_MIDAS_VERILATOR_FLAGS)"; \
		fi)
