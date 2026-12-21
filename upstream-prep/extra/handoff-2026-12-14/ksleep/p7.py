import re
src=open('/sp/ufs-dump.h').read()
blk=src[src.index('ufs_log_sfr[]'):]
blk=blk[:blk.index('\n};')]
sec=None; ents=[]
for m in re.finditer(r'\{"([^"]+)",\s*\(?(LOG_\w+|0x[0-9a-fA-F]+)\)?,',blk):
    n,v=m.group(1),m.group(2)
    if v.startswith('LOG_'):
        sec={'LOG_STD_HCI_SFR':0,'LOG_VS_HCI_SFR':1,'LOG_UNIPRO_SFR':2,'LOG_PMA_SFR':3}.get(v)
        continue
    if sec is None: continue
    ents.append((sec,int(v,16)))
# the calibration's own registers and the debug options
for o in (0x44,0x39a8,0x39b4): ents.append((2,o))
tab=',\n'.join('\t{ %d, %#06x }'%e for e in ents)
code='''
/* BRING-UP ONLY: the controller's state around a link start-up. */
static bool exynos_ufs_dbg = true;
module_param_named(dbg, exynos_ufs_dbg, bool, 0644);

static const struct {
	u8 sec;
	u16 off;
} exynos_ufs_dbg_regs[] = {
%s
};

static void exynos_ufs_dbg_dump(struct exynos_ufs *ufs, const char *when)
{
	static void __iomem *pma;
	static unsigned int nr;
	char line[160];
	unsigned int i, len = 0;

	if (!exynos_ufs_dbg)
		return;
	if (!pma)
		pma = ioremap(0x13204000, 0x4000);
	nr++;
	for (i = 0; i < ARRAY_SIZE(exynos_ufs_dbg_regs); i++) {
		u8 sec = exynos_ufs_dbg_regs[i].sec;
		u16 off = exynos_ufs_dbg_regs[i].off;
		u32 val;

		if (sec == 0)
			val = ufshcd_readl(ufs->hba, off);
		else if (sec == 1)
			val = hci_readl(ufs, off);
		else if (sec == 2)
			val = unipro_readl(ufs, off);
		else if (pma)
			val = readl(pma + off);
		else
			continue;
		len += scnprintf(line + len, sizeof(line) - len, " %%u.%%x=%%x",
				 sec, off, val);
		if (len > 120 || i == ARRAY_SIZE(exynos_ufs_dbg_regs) - 1) {
			dev_info(ufs->dev, "DBG %%u %%s:%%s\\n", nr, when, line);
			len = 0;
		}
	}
}
''' % tab
p='/work/src/linux-komodo/drivers/ufs/host/ufs-exynos.c'
s=open(p).read()
assert 'exynos_ufs_dbg_dump' not in s
a='static int exynos_ufs_pre_link(struct ufs_hba *hba)\n{'
assert s.count(a)==1
s=s.replace(a,code+'\n'+a)
a='''	/* hci */
	exynos_ufs_config_intr(ufs, DFES_DEF_L2_ERRS, UNIPRO_L2);'''
assert s.count(a)==1
s=s.replace(a,'''	exynos_ufs_dbg_dump(ufs, "before");

'''+a)
a='''	if (!(ufs->opts & EXYNOS_UFS_OPT_SKIP_CONFIG_PHY_ATTR)) {
		exynos_ufs_config_phy_time_attr(ufs);
		exynos_ufs_config_phy_cap_attr(ufs);
	}

	return 0;
}'''
assert s.count(a)==1
s=s.replace(a,'''	if (!(ufs->opts & EXYNOS_UFS_OPT_SKIP_CONFIG_PHY_ATTR)) {
		exynos_ufs_config_phy_time_attr(ufs);
		exynos_ufs_config_phy_cap_attr(ufs);
	}

	exynos_ufs_dbg_dump(ufs, "ready");

	return 0;
}''')
open(p,'w').write(s)
print(len(ents),'registers')
