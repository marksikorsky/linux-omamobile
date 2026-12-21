p='drivers/soc/samsung/gs101-pmu.c'
s=open(p).read()
a='''		pr_warn("%s(): SMC failed: %d\\n", __func__, (int)res.a0);

	return (int)res.a0;
}

/* Read/Modify/Write a protected PMU register. */'''
b='''		pr_warn("%s(): SMC failed: %d (register %#x)\\n", __func__,
			(int)res.a0, reg);

	return (int)res.a0;
}

/* Read/Modify/Write a protected PMU register. */'''
assert s.count(a)==1
open(p,'w').write(s.replace(a,b))
