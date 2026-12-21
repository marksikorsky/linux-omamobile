def patch(path, edits):
    s = open(path).read()
    for a, b, cnt in edits:
        assert s.count(a) == cnt, (path, a[:60], s.count(a))
        s = s.replace(a, b)
    open(path, 'w').write(s)

patch('drivers/ufs/host/ufs-exynos.c', [(
'''	ret = ufshcd_dme_set(hba, UIC_ARG_MIB(PA_LOCAL_TX_LCC_ENABLE), 0x0);
	if (ret)
		return ret;
	ret = ufshcd_dme_set(hba, UIC_ARG_MIB(N_DEVICEID), 0x0);
''',
'''	ret = ufshcd_dme_set(hba, UIC_ARG_MIB(PA_LOCAL_TX_LCC_ENABLE), 0x0);
	if (ret)
		return ret;
	/*
	 * The connection's attributes are locked while it is connected, and
	 * after a system sleep the host comes out of its reset with it so.
	 */
	ret = ufshcd_dme_set(hba, UIC_ARG_MIB(T_CONNECTIONSTATE), CPORT_IDLE);
	if (ret)
		return ret;
	ret = ufshcd_dme_set(hba, UIC_ARG_MIB(N_DEVICEID), 0x0);
''', 1)])
