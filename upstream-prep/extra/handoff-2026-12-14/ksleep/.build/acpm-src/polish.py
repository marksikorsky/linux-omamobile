from pathlib import Path
import difflib
orig=Path('orig.c').read_text()
s=Path('final.c').read_text()
s=s.replace('static void acpm_pm_event(','''static void acpm_publish_phase(u32 next)
{
	/* Publish the wake timestamp and counters before readers see a phase. */
	smp_store_release(&acpm_phase, next);
}

static void acpm_pm_event(''')
s=s.replace('smp_store_release(&acpm_phase, ACPM_WAKE);','acpm_publish_phase(ACPM_WAKE);')
for val in ('start ? ACPM_NOIRQ : ACPM_IRQ','ACPM_EARLY','ACPM_RESUME'):
 s=s.replace(f'WRITE_ONCE(acpm_phase, {val});',f'acpm_publish_phase({val});')
s=s.replace('u32 phase = smp_load_acquire(&acpm_phase);', '''/* Pair with acpm_publish_phase() before sampling the counters. */
	u32 phase = smp_load_acquire(&acpm_phase);''')
s=s.replace('ktime_get_mono_fast_ns()', 'ktime_get_ns()')
s=s.replace('acpm_sample_start(&sample, achan, xfer);', 'if (trace_s2idle)\n\t\t\tacpm_sample_start(&sample, achan, xfer);')
Path('checked.c').write_text(s)
path='drivers/firmware/samsung/exynos-acpm.c'
prefix="""Subject: [LOCAL LAB] firmware: samsung: trace ACPM queues on Komodo s2idle return

Distinguish a timeout after a mailbox submission from waiting for an
available queue slot. Reuse the register values read by the transfer.
Log at most eight PMIC and two DVFS and thermal requests each per wake,
only when explicitly requested. No command or response data is logged.

This is a diagnostic for the local Komodo kernel tree only.

"""
Path('../../acpm/queue-diag.patch').write_text(prefix+''.join(difflib.unified_diff(orig.splitlines(True),s.splitlines(True),fromfile='a/'+path,tofile='b/'+path)))
