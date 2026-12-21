from pathlib import Path
import difflib
orig=Path('orig.c').read_text()
s=Path('probe.c').read_text()
def change(a,b):
    global s
    if s.count(a)!=1: raise SystemExit(f'bad anchor {a!r}: {s.count(a)}')
    s=s.replace(a,b)
change('#include <linux/types.h>\n#include <linux/suspend.h>','#include <linux/suspend.h>\n#include <linux/types.h>')
change('u32 phase, order, pending;', 'u32 phase, order, pending, seq;')
change('const char *kind;', 'const char *kind, *stage;')
change('int i = c->id == 2 ? 0 : c->id == 0 ? 1 : c->id == 9 ? 2 : -1;\n\tu32 phase = smp_load_acquire(&acpm_phase);\n\n\tif (!phase || i < 0)\n\t\treturn;', '''u32 phase = smp_load_acquire(&acpm_phase);
	unsigned int i;

	if (!phase)
		return;
	switch (c->id) {
	case 2:
		i = 0;
		break;
	case 0:
		i = 1;
		break;
	case 9:
		i = 2;
		break;
	default:
		return;
	}''')
change('s2idle ch=%u n=%u phase=%u kind=%s wake_us=', 's2idle ch=%u n=%u phase=%u kind=%s stage=%s seq=%u wake_us=')
change('s->phase, s->kind, s->wake_us,','s->phase, s->kind, s->stage, s->seq, s->wake_us,')
change('acpm_sample_start(&sample, achan, xfer);\n\tmsg.chan_id', 'msg.chan_id')
change('tx_front = readl(achan->tx.front);', 'acpm_sample_start(&sample, achan, xfer);\n\t\ttx_front = readl(achan->tx.front);')
change('sample->rx_front = val;', 'sample->rx_front = val;\n\tsample->stage = "rx_slot";')
change('sample->tx_rear = val;', 'sample->tx_rear = val;\n\tsample->stage = "tx_slot";')
for text, suffix in [('RX front can not keep up with TX front.','rx'),('TX queue is full.','rear')]:
    start=s.index('dev_err(achan->acpm->dev, "'+text)
    end=s.index(');',start)+2
    change(s[start:end],'dev_err(achan->acpm->dev, "'+text+'\\n");')
change('ret = acpm_prepare_xfer(achan, xfer);','sample.stage = "prepare";\n\t\tret = acpm_prepare_xfer(achan, xfer);')
change('ret = mbox_send_message(achan->chan, (void *)&msg);','sample.stage = "send";\n\t\tif (sample.phase)\n\t\t\tsample.seq = achan->seqnum;\n\t\tret = mbox_send_message(achan->chan, (void *)&msg);')
start=s.index('scoped_guard(mutex, &achan->tx_lock)')
end=s.index('acpm_sample_end(&sample, achan, ret);',start)
block=s[start:end]
assert block.count('return ret;')==3
change(block,block.replace('return ret;', 'goto report;').replace('ret = acpm_wait_for_message_response', 'sample.stage = "poll";\n\tret = acpm_wait_for_message_response')[:-1]+'report:\n\t')
change('''if (ret)
			return ret;
		ret = devm_add_action_or_reset(dev, acpm_stop_trace, NULL);
		if (ret)
			return ret;''','''if (!ret)
			ret = devm_add_action_or_reset(dev, acpm_stop_trace, NULL);
		if (ret)
			dev_warn(dev, "s2idle diagnostics unavailable: %d\\n", ret);''')
change(' * @sample:\toptional early resume diagnostics.',' * @sample:       metadata for this transfer.')
change(' * @sample:\tmetadata for this transfer.\n * @next_tx_front:\tnext front index of the TX queue.',' * @next_tx_front:\tnext front index of the TX queue.\n * @sample:\t\tmetadata for this transfer.')
Path('final.c').write_text(s)
path='drivers/firmware/samsung/exynos-acpm.c'
Path('../../acpm/queue-diag.patch').write_text(''.join(difflib.unified_diff(orig.splitlines(True),s.splitlines(True),fromfile='a/'+path,tofile='b/'+path)))
