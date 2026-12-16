# Read last by `cy` (make -f Makefile -f introspect.mk -pRrq SHELL=/bin/true),
# so every variable the folder's makefiles define is visible here. It prints
# the folder's HELP_* lists (the text `make help` shows) for cy to parse; the
# rest of what cy needs (phony targets, default goal, makefile list) comes
# from make's own database dump (-p). SHELL=/bin/true means no recipe and no
# $(shell ...) can run while cy looks.
$(foreach v,$(sort $(filter HELP_%,$(.VARIABLES))),$(info __cy__ $(v) $($(v))))

.PHONY: __cy_introspect__
__cy_introspect__: ;
