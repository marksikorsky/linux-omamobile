from pathlib import Path
import difflib
orig=Path('orig.c').read_text()
s=orig
def change(a,b):
    global s
    if s.count(a)!=1: raise SystemExit(f'bad anchor {a!r}: {s.count(a)}')
    s=s.replace(a,b)
change('#include <linux/types.h>', '#include <linux/types.h>\n#include <linux/suspend.h>\n#include <trace/events/power.h>')
start='#define handle_to_acpm_info(h) container_of(h, struct acpm_info, handle)\n'
change(start,start+'\n'+Path('diag.inc').read_text().rstrip()+'\n')
change('bool *native_match)\n{','bool *native_match, struct acpm_sample *sample)\n{')
change('i = readl(achan->rx.rear);','i = readl(achan->rx.rear);\n\tacpm_sample_rx(sample, rx_front, i);')
for name in ('acpm_dequeue_by_polling','acpm_wait_for_message_response'):
    idx=s.index('static int '+name+'(')
    end=s.index(')\n{',idx)
    lead=s[s.rfind('\n',idx,end)+1:end].split('const')[0]
    s=s[:end]+',\n'+lead+'struct acpm_sample *sample'+s[end:]
    before=s.rfind(' */',0,idx)
    x=s.rfind(' *\n * Return:',0,idx)
    if x!=-1 and x>s.rfind('/**',0,idx): s=s[:x]+' * @sample: metadata for this transfer.\n'+s[x:]
change('acpm_get_rx(achan, xfer, &native_match)', 'acpm_get_rx(achan, xfer, &native_match, sample)')
change('acpm_dequeue_by_polling(achan, xfer)', 'acpm_dequeue_by_polling(achan, xfer, sample)')
change(' * @native_match:', ' * @sample:\toptional early resume diagnostics.\n * @native_match:')
change(' * @next_tx_front:', ' * @sample:\tmetadata for this transfer.\n * @next_tx_front:')
change('static int acpm_wait_for_queue_slots(struct acpm_chan *achan, u32 next_tx_front)', 'static int acpm_wait_for_queue_slots(struct acpm_chan *achan, u32 next_tx_front,\n\t\t\t\t     struct acpm_sample *sample)')
change('if (ret) {\n\t\tdev_err(achan->acpm->dev, "RX front can not keep up with TX front.\\n");', '''sample->rx_front = val;
	if (ret) {
		dev_err(achan->acpm->dev, "RX front can not keep up with TX front. ch=%u qlen=%u next=%u rx=%u\\n",
			achan->id, achan->qlen, next_tx_front, val);''')
change('if (ret)\n\t\tdev_err(achan->acpm->dev, "TX queue is full.\\n");', '''sample->tx_rear = val;
	if (ret)
		dev_err(achan->acpm->dev, "TX queue is full. ch=%u qlen=%u next=%u rear=%u\\n",
			achan->id, achan->qlen, next_tx_front, val);''')
change('struct exynos_mbox_msg msg;', 'struct exynos_mbox_msg msg;\n\tstruct acpm_sample sample = {};')
change('msg.chan_id = xfer->acpm_chan_id;', 'acpm_sample_start(&sample, achan, xfer);\n\tmsg.chan_id = xfer->acpm_chan_id;')
change('ret = acpm_wait_for_queue_slots(achan, idx);', '''sample.tx_front = tx_front;
		if (sample.phase)
			sample.pending = hweight_long(READ_ONCE(achan->bitmap_seqnum[0]));
		ret = acpm_wait_for_queue_slots(achan, idx, &sample);''')
change('return acpm_wait_for_message_response(achan, xfer);','''ret = acpm_wait_for_message_response(achan, xfer, &sample);
	acpm_sample_end(&sample, achan, ret);
	return ret;''')
change('return devm_of_platform_populate(dev);','''if (trace_s2idle && of_machine_is_compatible("google,zumapro-komodo")) {
		ret = register_trace_suspend_resume(acpm_pm_event, NULL);
		if (ret)
			return ret;
		ret = devm_add_action_or_reset(dev, acpm_stop_trace, NULL);
		if (ret)
			return ret;
	}
	return devm_of_platform_populate(dev);''')
Path('probe.c').write_text(s)
path='drivers/firmware/samsung/exynos-acpm.c'
Path('../../acpm/queue-diag.patch').write_text(''.join(difflib.unified_diff(orig.splitlines(True),s.splitlines(True),fromfile='a/'+path,tofile='b/'+path)))
