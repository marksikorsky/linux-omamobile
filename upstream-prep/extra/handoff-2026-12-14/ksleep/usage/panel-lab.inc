/* Built only into komodo_scan.ko in the external module test directory.
 * Bind at most once, before a display manager, only on the #8 Komodo kernel.
 * The in-tree driver's first struct member is a struct drm_device, verified
 * with the #8 source hash. No driver-private offsets, direct register access
 * or changes to the embedded DRM device. Nothing is installed in modules/.
 */
static int __init komodo_scan_init(void)
{
	struct device_driver *lab = &gs_decon_platform_driver.driver;
	struct device *dev;
	struct drm_device *drm;
	bool ready = false;
	int ret;

	if (!of_machine_is_compatible("google,zumapro-komodo") ||
	    ktime_get_boottime_seconds() > 65 ||
	    stage != GS_DECON_STAGE_KMS || !fbdev ||
	    max_refresh != GS_DECON_BOOT_HZ || screen_off != 1)
		return -EINVAL;

	dev = bus_find_device_by_name(&platform_bus_type, NULL,
				      "19470000.display-controller");
	if (!dev)
		return -ENODEV;

	device_lock(dev);
	if (dev->driver && !strcmp(dev->driver->name, "gs-decon") &&
	    !device_has_driver_override(dev) && device_is_bound(dev)) {
		drm = dev_get_drvdata(dev);
		if (drm && drm->dev == dev && drm->registered &&
		    !strcmp(drm->driver->name, "gs-decon")) {
			mutex_lock(&drm->filelist_mutex);
			ready = list_empty(&drm->filelist) &&
				list_is_singular(&drm->filelist_internal);
			mutex_unlock(&drm->filelist_mutex);
		}
	}
	device_unlock(dev);
	ret = -EBUSY;
	if (!ready)
		goto out;

	ret = platform_driver_register(&gs_decon_platform_driver);
	if (ret)
		goto out;
	ret = device_set_driver_override(dev, lab->name);
	if (ret)
		goto unregister;
	ret = device_reprobe(dev);
	device_set_driver_override(dev, "");
	if (dev->driver == lab) {
		dev_info(dev, "Komodo one-boot trial bound, idle disabled\n");
		ret = 0;
		goto out;
	}
	dev_warn(dev, "probe returned %d, reverting to built-in driver\n", ret);
	ret = -ENODEV;
unregister:
	platform_driver_unregister(&gs_decon_platform_driver);
	if (!dev->driver) {
		int fallback = device_attach(dev);

		dev_warn(dev, "stock attach result %d\n", fallback);
	}
out:
	put_device(dev);
	return ret;
}
/* No unload while the display might still be in use. */
module_init(komodo_scan_init);
