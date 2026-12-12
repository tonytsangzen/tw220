// SPDX-License-Identifier: GPL-2.0-only
/*
 * Sharp N1 (Raydium RM69380 based) dual-DSI panel in the Robo & Kala TW220
 * (Qualcomm SC8280XP) tablet.
 *
 * Panel: 2560x1600 (two DSI links, 1280x1600 each), 60 Hz, 24 bpp.
 * The power-up sequence and the MIPI DCS init table were taken from the vendor
 * device tree (robo-kala-ntmer-tw220/display/{panel.dts,panel.dtsi}) via
 * linux-mdss-dsi-panel-driver-generator, and cross-checked against
 * panel-raydium-rm69380.c (Lenovo J716F variant) for the plumbing.
 *
 * Rails:
 *   vddio  - PMIC LDO (vreg_l2b), must be on before anything else
 *   blen   - DSI_PANEL_MODE_SELECT in the vendor XML (pmc8280_1 gpio 8)
 *   blreg  - pmc8280_1 gpio 9
 *   avdd   - GPIO-controlled boost (tlmm 55)
 *   avee   - GPIO-controlled negative rail (tlmm 25)
 *
 * Despite their DT names, blen and blreg are DDIC supply enables, not
 * backlight controls: with either one low the DDIC stops answering on DSI and
 * comes back in its power-on defaults, so both must be high before the reset
 * pulse and stay high for as long as the panel is in use.  UEFI leaves all
 * four GPIOs high.
 *
 * Brightness goes over DSI (MIPI_DCS_SET_DISPLAY_BRIGHTNESS, 11 bits).
 */

#include <linux/backlight.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_device.h>
#include <linux/of_graph.h>
#include <linux/regulator/consumer.h>

#include <video/mipi_display.h>

#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>
#include <drm/drm_probe_helper.h>

struct n1_rm69380_panel {
	struct drm_panel panel;
	struct mipi_dsi_device *dsi[2];
	struct regulator *vddio;
	struct gpio_desc *reset_gpio;
	struct gpio_desc *avdd_gpio;
	struct gpio_desc *avee_gpio;
	struct gpio_desc *blreg_gpio;
	struct gpio_desc *blen_gpio;
	u16 brightness;
	bool dsi_ready;
};

/* The DDIC brightness register is 11 bits wide. */
#define N1_MAX_BRIGHTNESS	2047

static bool continuous_clock;
module_param_named(continuous_clock, continuous_clock, bool, 0644);
MODULE_PARM_DESC(continuous_clock,
	"use a continuous DSI clock instead of the default non-continuous clock");

static inline
struct n1_rm69380_panel *to_n1_panel(struct drm_panel *panel)
{
	return container_of(panel, struct n1_rm69380_panel, panel);
}

static void n1_reset(struct n1_rm69380_panel *ctx)
{
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);
	usleep_range(8000, 9000);
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	usleep_range(8000, 9000);
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);
	msleep(30);
}

static int n1_on_link(struct mipi_dsi_device *dsi)
{
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = dsi };

	dsi->mode_flags |= MIPI_DSI_MODE_LPM;

	/* The vendor script waits 50 ms after reset before its first DCS write. */
	msleep(50);

	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xd1);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xd3, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xd0, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xd2, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xd4, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xb4, 0x01);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xa1);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xb1, 0x04);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xcd, 0x6b);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xce, 0xbb);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0x40);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xb3, 0x08);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0x26);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x32, 0x07);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xfd);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x80, 0x04);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x83, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xd0);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x7e, 0x80);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xd2);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x23, 0x56);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xa1);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xb3, 0x3f);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xe3, 0x03);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xc3, 0x83);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xc4, 0xff);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xc5, 0x5f);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xfd);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xee, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xef, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0xa0);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x40, 0x3c);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x53, 0x28);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xc2, 0x08);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x35, 0x00);
	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0x51, 0x00, 0xff);

	mipi_dsi_dcs_exit_sleep_mode_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 112);

	mipi_dsi_dcs_set_display_on_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 48);

	return dsi_ctx.accum_err;
}

/*
 * In bonded dual-DSI mode msm prepares both controllers before the DSI1
 * trigger, while the DSI0 call itself is a short-circuit.  Keep one call per
 * registered link: this matches the vendor controller mapping.
 */
static int n1_on(struct n1_rm69380_panel *ctx)
{
	int ret, i;

	for (i = 0; i < ARRAY_SIZE(ctx->dsi); i++) {
		if (!ctx->dsi[i])
			continue;

		ret = n1_on_link(ctx->dsi[i]);
		if (ret < 0) {
			dev_err(ctx->panel.dev, "DCS init failed on DSI%d: %d\n",
				i, ret);
			return ret;
		}
	}

	return 0;
}

static void n1_off_link(struct mipi_dsi_device *dsi)
{
	struct mipi_dsi_multi_context dsi_ctx = { .dsi = dsi };

	dsi->mode_flags &= ~MIPI_DSI_MODE_LPM;

	mipi_dsi_dcs_write_seq_multi(&dsi_ctx, 0xfe, 0x00);
	mipi_dsi_dcs_set_display_off_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 40);
	mipi_dsi_dcs_enter_sleep_mode_multi(&dsi_ctx);
	mipi_dsi_msleep(&dsi_ctx, 40);
}

static void n1_off(struct n1_rm69380_panel *ctx)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(ctx->dsi); i++) {
		if (!ctx->dsi[i])
			continue;

		n1_off_link(ctx->dsi[i]);
	}
}

static void n1_power_off(struct n1_rm69380_panel *ctx)
{
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	gpiod_set_value_cansleep(ctx->avee_gpio, 0);
	gpiod_set_value_cansleep(ctx->avdd_gpio, 0);
	gpiod_set_value_cansleep(ctx->blreg_gpio, 0);
	gpiod_set_value_cansleep(ctx->blen_gpio, 0);
	regulator_disable(ctx->vddio);
}

static int n1_prepare(struct drm_panel *panel)
{
	struct n1_rm69380_panel *ctx = to_n1_panel(panel);
	int ret;

	ctx->dsi_ready = false;

	ret = regulator_enable(ctx->vddio);
	if (ret < 0)
		return ret;

	/* The DDIC must be powered before it is reset and programmed. */
	gpiod_set_value_cansleep(ctx->blen_gpio, 1);
	gpiod_set_value_cansleep(ctx->blreg_gpio, 1);
	msleep(20);

	gpiod_set_value_cansleep(ctx->avdd_gpio, 1);
	msleep(15);
	gpiod_set_value_cansleep(ctx->avee_gpio, 1);
	msleep(5);

	n1_reset(ctx);

	ret = n1_on(ctx);
	if (ret < 0) {
		n1_power_off(ctx);
		return ret;
	}

	/* The backlight core may have called us before DSI power-on.  Do the
	 * first real brightness transfer only after both links are initialized. */
	ctx->dsi_ready = true;
	ret = backlight_update_status(ctx->panel.backlight);
	if (ret < 0)
		/* Keep the panel running: n1_on() already enabled display output. */
		dev_err(panel->dev, "initial brightness update failed: %d\n", ret);

	return 0;
}

static int n1_unprepare(struct drm_panel *panel)
{
	struct n1_rm69380_panel *ctx = to_n1_panel(panel);

	ctx->dsi_ready = false;

	/* Sleep-in has to reach the DDIC while it is still powered. */
	n1_off(ctx);
	n1_power_off(ctx);

	return 0;
}

static const struct drm_display_mode n1_mode = {
	.clock = (2560 + 32 + 12 + 38) * (1600 + 20 + 4 + 8) * 60 / 1000,
	.hdisplay = 2560,
	.hsync_start = 2560 + 32,
	.hsync_end = 2560 + 32 + 12,
	.htotal = 2560 + 32 + 12 + 38,
	.vdisplay = 1600,
	.vsync_start = 1600 + 20,
	.vsync_end = 1600 + 20 + 4,
	.vtotal = 1600 + 20 + 4 + 8,
	.width_mm = 302,
	.height_mm = 188,
	.type = DRM_MODE_TYPE_DRIVER,
};

static int n1_get_modes(struct drm_panel *panel,
			struct drm_connector *connector)
{
	return drm_connector_helper_get_modes_fixed(connector, &n1_mode);
}

static const struct drm_panel_funcs n1_panel_funcs = {
	.prepare = n1_prepare,
	.unprepare = n1_unprepare,
	.get_modes = n1_get_modes,
};

static int n1_bl_update_status(struct backlight_device *bl)
{
	struct mipi_dsi_device *primary = bl_get_data(bl);
	struct n1_rm69380_panel *ctx = mipi_dsi_get_drvdata(primary);
	struct mipi_dsi_device *dsi = ctx->dsi[1] ?: ctx->dsi[0];
	u16 brightness = backlight_get_brightness(bl);
	int ret;

	/* Preserve the requested level across probe/blanking callbacks that can
	 * run before the DSI hosts are powered. */
	ctx->brightness = brightness;
	if (!ctx->dsi_ready)
		return 0;

	dsi->mode_flags &= ~MIPI_DSI_MODE_LPM;
	ret = mipi_dsi_dcs_set_display_brightness_large(dsi, brightness);
	dsi->mode_flags |= MIPI_DSI_MODE_LPM;
	if (ret)
		dev_err(&dsi->dev, "setting brightness %u failed: %d\n",
			brightness, ret);

	return ret;
}

static int n1_bl_get_brightness(struct backlight_device *bl)
{
	struct mipi_dsi_device *dsi = bl_get_data(bl);
	struct n1_rm69380_panel *ctx = mipi_dsi_get_drvdata(dsi);

	/* Reads are not supported by the bonded panel manager; return our cache. */
	return ctx->brightness;
}

static const struct backlight_ops n1_bl_ops = {
	.update_status = n1_bl_update_status,
	.get_brightness = n1_bl_get_brightness,
};

static struct backlight_device *
n1_create_backlight(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	const struct backlight_properties props = {
		.type = BACKLIGHT_RAW,
		/* UEFI default is 80 %. */
		.brightness = N1_MAX_BRIGHTNESS * 8 / 10,
		.max_brightness = N1_MAX_BRIGHTNESS,
	};

	return devm_backlight_device_register(dev, dev_name(dev), dev, dsi,
					      &n1_bl_ops, &props);
}

static int n1_probe(struct mipi_dsi_device *dsi)
{
	struct mipi_dsi_host *dsi_sec_host;
	struct n1_rm69380_panel *ctx;
	struct device *dev = &dsi->dev;
	struct device_node *dsi_sec;
	int ret, i;

	ctx = devm_drm_panel_alloc(dev, struct n1_rm69380_panel, panel,
				   &n1_panel_funcs, DRM_MODE_CONNECTOR_DSI);
	if (IS_ERR(ctx))
		return PTR_ERR(ctx);

	ctx->vddio = devm_regulator_get(dev, "vddio");
	if (IS_ERR(ctx->vddio))
		return dev_err_probe(dev, PTR_ERR(ctx->vddio),
				     "Failed to get vddio regulator\n");

	ctx->reset_gpio = devm_gpiod_get(dev, "reset", GPIOD_OUT_HIGH);
	if (IS_ERR(ctx->reset_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->reset_gpio),
				     "Failed to get reset-gpios\n");

	ctx->avdd_gpio = devm_gpiod_get_optional(dev, "avdd", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->avdd_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->avdd_gpio),
				     "Failed to get avdd-gpios\n");

	ctx->avee_gpio = devm_gpiod_get_optional(dev, "avee", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->avee_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->avee_gpio),
				     "Failed to get avee-gpios\n");

	ctx->blreg_gpio = devm_gpiod_get_optional(dev, "blreg", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->blreg_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->blreg_gpio),
				     "Failed to get blreg-gpios\n");

	ctx->blen_gpio = devm_gpiod_get_optional(dev, "blen", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->blen_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->blen_gpio),
				     "Failed to get blen-gpios\n");

	dsi_sec = of_graph_get_remote_node(dsi->dev.of_node, 1, -1);
	if (dsi_sec) {
		const struct mipi_dsi_device_info info = { "RM69380 DSI1", 0,
							   dsi_sec };

		dsi_sec_host = of_find_mipi_dsi_host_by_node(dsi_sec);
		of_node_put(dsi_sec);
		if (!dsi_sec_host)
			return dev_err_probe(dev, -EPROBE_DEFER,
					     "Cannot get secondary DSI host\n");

		ctx->dsi[1] =
			devm_mipi_dsi_device_register_full(dev, dsi_sec_host, &info);
		if (IS_ERR(ctx->dsi[1]))
			return dev_err_probe(dev, PTR_ERR(ctx->dsi[1]),
					     "Cannot get secondary DSI node\n");

		mipi_dsi_set_drvdata(ctx->dsi[1], ctx);
	}

	ctx->dsi[0] = dsi;
	mipi_dsi_set_drvdata(dsi, ctx);

	ctx->panel.prepare_prev_first = true;

	ctx->panel.backlight = n1_create_backlight(dsi);
	if (IS_ERR(ctx->panel.backlight))
		return dev_err_probe(dev, PTR_ERR(ctx->panel.backlight),
				     "Failed to create backlight\n");
	ctx->brightness = ctx->panel.backlight->props.brightness;

	drm_panel_add(&ctx->panel);

	for (i = 0; i < ARRAY_SIZE(ctx->dsi); i++) {
		if (!ctx->dsi[i])
			continue;

		ctx->dsi[i]->lanes = 4;
		ctx->dsi[i]->format = MIPI_DSI_FMT_RGB888;
		ctx->dsi[i]->mode_flags = MIPI_DSI_MODE_VIDEO |
					  MIPI_DSI_MODE_NO_EOT_PACKET;
		if (!continuous_clock)
			ctx->dsi[i]->mode_flags |= MIPI_DSI_CLOCK_NON_CONTINUOUS;

		ret = devm_mipi_dsi_attach(dev, ctx->dsi[i]);
		if (ret < 0) {
			drm_panel_remove(&ctx->panel);
			return dev_err_probe(dev, ret,
					     "Failed to attach to DSI%d\n", i);
		}
	}

	return 0;
}

static void n1_remove(struct mipi_dsi_device *dsi)
{
	struct n1_rm69380_panel *ctx = mipi_dsi_get_drvdata(dsi);

	drm_panel_remove(&ctx->panel);
}

static const struct of_device_id n1_of_match[] = {
	{ .compatible = "sharp,n1-rm69380" },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(of, n1_of_match);

static struct mipi_dsi_driver n1_panel_driver = {
	.probe = n1_probe,
	.remove = n1_remove,
	.driver = {
		.name = "panel-sharp-n1-rm69380",
		.of_match_table = n1_of_match,
	},
};
module_mipi_dsi_driver(n1_panel_driver);

MODULE_DESCRIPTION("Sharp N1 (RM69380) dual-DSI panel, Robo & Kala TW220");
MODULE_LICENSE("GPL");
