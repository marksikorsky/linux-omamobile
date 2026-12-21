/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * KM4, native 60 Hz only. DSC parameters and panel commands from Google
 * display/panels/caimito panel-gs-km4.c (android-gs-caimito-6.1-android16,
 * wqhd_pps_config, km4_enable, km4_set_panel_feat_te and manual HS mode).
 * The panel driver owns sleep, display on/off and brightness.
 */
#include <drm/display/drm_dsc_helper.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_panel.h>
#include <video/mipi_display.h>

static const struct drm_dsc_config km4_dsc = {
	.dsc_version_major = 1, .dsc_version_minor = 2,
	.pic_width = 1344, .pic_height = 2992,
	.slice_count = 2, .slice_width = 672, .slice_height = 34,
	.slice_chunk_size = 672, .line_buf_depth = 9,
	.bits_per_component = 8, .bits_per_pixel = 128,
	.convert_rgb = true, .block_pred_enable = true,
	.initial_dec_delay = 592, .initial_xmit_delay = 512,
	.initial_scale_value = 32, .initial_offset = 6144, .final_offset = 4336,
	.scale_decrement_interval = 9, .scale_increment_interval = 932,
	.first_line_bpg_offset = 12, .nfl_bpg_offset = 745, .slice_bpg_offset = 616,
	.flatness_min_qp = 3, .flatness_max_qp = 12,
	.rc_tgt_offset_high = 3, .rc_tgt_offset_low = 3, .rc_edge_factor = 6,
	.rc_quant_incr_limit0 = 11, .rc_quant_incr_limit1 = 11, .rc_model_size = 8192,
	.rc_buf_thresh = { 14, 28, 42, 56, 70, 84, 98, 105, 112, 119, 121, 123, 125, 126 },
	.rc_range_params = {
		{ 0, 4, 2 }, { 0, 4, 0 }, { 1, 5, 0 }, { 1, 6, 62 }, { 3, 7, 60 },
		{ 3, 7, 58 }, { 3, 7, 56 }, { 3, 8, 56 }, { 3, 9, 56 }, { 3, 10, 54 },
		{ 5, 11, 54 }, { 5, 12, 52 }, { 5, 13, 52 }, { 7, 13, 52 }, { 13, 15, 52 },
	},
};

static int km4_start(struct drm_panel *panel, struct mipi_dsi_device *dsi)
{
	struct drm_dsc_picture_parameter_set pps;
	struct mipi_dsi_multi_context ctx = { .dsi = dsi };
	struct mipi_dsi_multi_context lock = { .dsi = dsi };

	if (panel->prepared || panel->enabled)
		return -EBUSY;
	drm_dsc_pps_payload_pack(&pps, &km4_dsc);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0x9d, 0x01);
	mipi_dsi_picture_parameter_set_multi(&ctx, &pps);
	if (ctx.accum_err)
		return ctx.accum_err;
	drm_panel_prepare(panel);
	if (!panel->prepared)
		return -EIO;

	mipi_dsi_dcs_write_seq_multi(&ctx, MIPI_DCS_SET_TEAR_ON);
	mipi_dsi_dcs_set_column_address_multi(&ctx, 0, km4_dsc.pic_width - 1);
	mipi_dsi_dcs_set_page_address_multi(&ctx, 0, km4_dsc.pic_height - 1);
	if (ctx.accum_err)
		return ctx.accum_err;

	/* WQHD, 8-bit, manual HS refresh and fixed TE at 60 Hz. */
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xf0, 0x5a, 0x5a);
#ifdef KOMODO_KM4_FFC
	/* KM4 init at the boot link rate of 1368 Mbps. Restore the four
	 * lane groups with FFC off, as in panel-gs-km4.c km4_init_cmds. */
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb0, 0x00, 0x36, 0xc5);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xc5, 0x10, 0x10, 0x50, 0x05,
		0x4d, 0x31, 0x40, 0x00, 0x40, 0x00, 0x40, 0x00,
		0x4d, 0x31, 0x40, 0x00, 0x40, 0x00, 0x40, 0x00,
		0x4d, 0x31, 0x40, 0x00, 0x40, 0x00, 0x40, 0x00,
		0x4d, 0x31, 0x40, 0x00, 0x40, 0x00, 0x40, 0x00);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xf7, 0x0f);
#endif
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xc3, 0x0c);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb0, 0x00, 0x01, 0xf2);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xf2, 0x01);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb9, 0x51);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb0, 0x00, 0x08, 0xb9);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb9, 0x0b, 0x9a, 0x00, 0x1f,
				     0x0b, 0x9a, 0x00, 0x1f);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb0, 0x00, 0x02, 0xb9);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb9, 0x01);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xf2, 0x01);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0x60, 0x00);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xb0, 0x00, 0x01, 0xbd);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xbd, 0x01);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xbd, 0x21);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0x60, 0x01);
	mipi_dsi_dcs_write_seq_multi(&ctx, 0xf7, 0x0f);
	mipi_dsi_dcs_write_seq_multi(&lock, 0xf0, 0xa5, 0xa5);
	if (lock.accum_err)
		return lock.accum_err;
	mipi_dsi_dcs_write_seq_multi(&ctx, MIPI_DCS_WRITE_CONTROL_DISPLAY, 0x20);
	if (ctx.accum_err)
		return ctx.accum_err;
	msleep(35);
	drm_panel_enable(panel);
	return panel->enabled ? 0 : -EIO;
}
