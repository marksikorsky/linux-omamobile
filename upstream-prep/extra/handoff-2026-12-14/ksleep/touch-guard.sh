# SPDX-License-Identifier: GPL-2.0-only
# Sourced by both supervised tests. An IRQ can be a controller message,
# not necessarily a tap. Cancel on either. Never open an evdev node.
touch_init() {
    local action
    local -a inputs
    touch_device=/sys/bus/spi/drivers/synaptics-tcm/spi0.0
    [[ -L $touch_device ]] || return 1
    inputs=("$touch_device"/input/input[0-9]*)
    (( ${#inputs[@]} == 1 )) || return 1
    touch_input=${inputs[0]}
    # tcm_probe requests an exclusive IRQ named dev_name(dev), not the
    # driver's name. The Linux IRQ number can change between boots.
    action=$(grep -Fxl 'spi0.0' /sys/kernel/irq/[0-9]*/actions) || return 1
    [[ $action != *$'\n'* ]] || return 1
    touch_irq=${action%/actions}
    touch_sample
}

touch_sample() {
    local counts
    [[ -L $touch_device && $(<"$touch_input/name") == 'Synaptics TouchComm Touchscreen' &&
       $(<"$touch_input/inhibited") == 0 && $(<"$touch_irq/actions") == spi0.0 ]] || return 1
    counts=$(<"$touch_irq/per_cpu_count") || return 1
    # Eight possible CPUs on zumapro. Compare the whole vector, including
    # offline CPUs, so a wrap, reset or an IRQ on a different CPU counts.
    [[ $counts =~ ^[0-9]{1,10}(,[0-9]{1,10}){7}$ ]] || return 1
    touch_stamp="${touch_irq##*/}:${touch_input##*/}:$counts"
}

touch_quiet() {
    touch_sample && [[ $touch_stamp == "$touch_start" ]]
}
