frappe.provide("ivm");

ivm.ARM_CONFIRM_TIMEOUT_MS = 4000;

ivm.ARM_CONFIRM_REPLACED_VARIANTS = /\bbtn-(default|secondary|primary|light|ghost)\b/g; // their hover colours (grey) would override the armed red

/**
 * Two-click inline confirm: the first click turns the button red with `confirm_label`,
 * a second click within ivm.ARM_CONFIRM_TIMEOUT_MS runs `on_confirmed`, otherwise it reverts.
 * Handles legacy `.btn` buttons and Espresso `.es-button` buttons (e.g. dialog footers).
 * Use instead of frappe.confirm where a modal would disrupt the UI (it collapses an open grid row form).
 * Returns a function that disarms the button.
 */
ivm.arm_confirm_button = function ($btn, confirm_label, on_confirmed) {
	const is_espresso = $btn.hasClass("es-button");
	const $espresso_label = $btn.find(".es-button__label").first();
	const $text = $espresso_label.length ? $espresso_label : $btn;
	const original_label = $text.text();
	const original_class = $btn.attr("class");
	const original_theme = $btn.attr("data-theme");
	const original_variant = $btn.attr("data-variant");
	let armed = false;
	let timer = null;

	function restore_attr(name, value) {
		if (value === undefined) $btn.removeAttr(name);
		else $btn.attr(name, value);
	}

	function show_armed() {
		// Measure at arm time, not setup: setup can run before a dialog finishes laying out.
		$btn.css("min-width", $btn.outerWidth() + "px");
		$text.text(confirm_label);
		if (is_espresso) {
			$btn.attr({ "data-theme": "red", "data-variant": "solid" });
			return;
		}
		const armed_class = original_class.replace(ivm.ARM_CONFIRM_REPLACED_VARIANTS, "");
		$btn.attr("class", `${armed_class} btn-danger ivm-armed-confirm`);
	}

	function disarm() {
		armed = false;
		clearTimeout(timer);
		$text.text(original_label);
		$btn.css("min-width", "");
		if (is_espresso) {
			restore_attr("data-theme", original_theme);
			restore_attr("data-variant", original_variant);
			return;
		}
		$btn.attr("class", original_class);
	}

	$btn.on("click", () => {
		if (!armed) {
			armed = true;
			show_armed();
			timer = setTimeout(disarm, ivm.ARM_CONFIRM_TIMEOUT_MS);
			return;
		}
		disarm();
		on_confirmed();
	});

	return disarm;
};
