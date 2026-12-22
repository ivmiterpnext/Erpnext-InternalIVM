/**
 * Draw an SVG diagram of a machine's column (bin stack) layout. Pure
 * function, no side effects — callers handle click delegation and DOM
 * insertion.
 *
 * Requires groupByColumn/binsTotalHeight from machine_detail_grids.js.
 *
 * @param {object} profile - from getColumnProfile (needs columns, columnHeight, equipmentType, adaMax)
 * @param {object[]} bins - bins array (bin_type, bin_size, bin_number, column)
 * @param {object} [opts] - { selectedColumn: number|null - 1-based column whose outer frame is drawn in blue (e.g. the toolbar's active-column selector; SmartTower also takes selectedSide to pick the side), armedDeleteColumn: number|null - 1-based column whose trash icon is mid-confirm (rendered as a filled "OK?" button instead of the normal hover-trash), scale: number px/inch (default 6), containerWidth: number px - measured width of the diagram container; when given, column width is calibrated against the equipment type's MAXIMUM possible column count (see maxColumnsFor), not the row's own column count, so a given equipment type's per-column width stays constant whether 1, 2, 3 (or 5, for vault) of its columns are actually populated. Height is always driven by scale alone, so this never distorts bin proportions. readOnly: boolean - when true, suppresses the add-column button, delete-column trash/confirm icons, and the hover CSS that reveals them, for non-interactive display contexts (e.g. Warehouse Request's embedded read-only view). }
 * @returns {string} SVG markup
 */
let _columnSvgSeq = 0;

/**
 * Maximum columns this equipment type can ever have — NOT the current row's actual
 * column count. Calibrating column width against this (fixed per equipment type) rather than
 * the row's own column count keeps a given equipment type's per-column size constant no
 * matter how many of its columns happen to be populated: a 1-column SmartSync uses the same
 * column width a 3-column SmartSync would, it just leaves the rest of the box empty instead
 * of stretching to fill it.
 *
 * SmartLocker shares SmartSync's physical column height/width (same standard/3D dimensions),
 * so it's calibrated against SmartSync's max column count too, keeping both equipment types'
 * per-column pixel width identical instead of SmartLocker's single column stretching to fill
 * its whole container width.
 */
function maxColumnsFor(equipmentType) {
	if (equipmentType === "SmartVault") return VAULT_COLUMNS;
	return SMARTSYNC_MAX_COLUMNS;
}

/**
 * SmartTower: two side groups ("Left", "Right"). Only addressable columns are drawn (absorbed
 * columns of a merged pair are skipped); a merged pair's survivor is drawn double-width
 * (2 * columnWidth + gap) in its single slot. Merge state comes from the profile, not per bin.
 */
function renderTowerSvg(profile, bins, opts) {
	const scale = opts.scale || 6;
	const gap = 3;
	const sideGap = 24;
	const labelHeight = 20;
	const hatchId = `ivm-hatch-${++_columnSvgSeq}`;

	const addressable = towerAddressableColumns(bins, profile);
	const slotsBySide = profile.sides.map((side) =>
		addressable
			.filter((c) => c.side === side)
			.map((c) => ({
				...c,
				units: towerIsDoubleWideColumn(
					side,
					c.column,
					profile.outerPairMerged,
					profile.innerPairMerged
				)
					? 2
					: 1,
			}))
	);
	const allSlots = slotsBySide.flat();
	const totalUnits = allSlots.reduce((sum, s) => sum + s.units, 0);
	// Gaps that don't scale with column width: between slots on a side and inside a double-wide.
	const slotGaps =
		slotsBySide.reduce((sum, slots) => sum + Math.max(0, slots.length - 1) * gap, 0) +
		allSlots.reduce((sum, s) => sum + (s.units - 1) * gap, 0);
	const sideGaps = (profile.sides.length - 1) * sideGap;
	let columnWidth = 64;
	if (opts.containerWidth && totalUnits) {
		columnWidth = Math.max(
			20,
			Math.floor((opts.containerWidth - slotGaps - sideGaps) / totalUnits)
		);
	}
	const slotWidth = (units) => units * columnWidth + (units - 1) * gap;
	const sideWidths = slotsBySide.map((slots) =>
		slots.reduce((sum, s, i) => sum + slotWidth(s.units) + (i > 0 ? gap : 0), 0)
	);
	const totalWidth = sideWidths.reduce((sum, w) => sum + w, 0) + sideGaps;
	const columnHeightPx = profile.columnHeight * scale;

	const maxOverPx = Math.max(
		0,
		...allSlots.map(
			(slot) => Math.max(0, binsTotalHeight(slot.bins) - profile.columnHeight) * scale
		)
	);
	const totalHeight = labelHeight + columnHeightPx + maxOverPx + 14 + (maxOverPx > 0 ? 12 : 0);

	let svg = `<svg class="ivm-column-svg" width="${totalWidth}" height="${totalHeight}" xmlns="http://www.w3.org/2000/svg">`;
	svg += `<defs><pattern id="${hatchId}" width="6" height="6" patternTransform="rotate(45)" patternUnits="userSpaceOnUse"><line x1="0" y1="0" x2="0" y2="6" stroke="#e3e8ea" stroke-width="2" /></pattern></defs>`;

	let sideX = 0;
	profile.sides.forEach((side, sideIndex) => {
		svg += `<text x="${
			sideX + sideWidths[sideIndex] / 2
		}" y="12" text-anchor="middle" font-size="12" font-weight="bold" fill="#49545e">${side}</text>`;

		let x = sideX;
		slotsBySide[sideIndex].forEach(({ column, bins: colBins, units }) => {
			const w = slotWidth(units);
			svg += `<g class="ivm-column-group" data-side="${side}" data-column="${column}">`;
			svg += `<text x="${x + w / 2}" y="${
				labelHeight - 6
			}" text-anchor="middle" font-size="10" fill="#8d99a6">Col ${column}</text>`;

			let y = labelHeight;
			let runningTotal = 0;
			colBins.forEach((bin) => {
				const size = parseInt(bin.bin_size, 10) || 0;
				const h = size * scale;
				runningTotal += size;
				const isOver = runningTotal > profile.columnHeight;
				const fill = isOver ? "#ffeded" : "#f4f5f6";
				const stroke = isOver ? "#d33" : "#d1d8dd";
				svg += `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${fill}" stroke="${stroke}" stroke-width="1" />`;
				if (h >= 14) {
					const label = bin.bin_number ? `${bin.bin_number} - ${size}"` : `${size}"`;
					svg += `<text x="${x + w / 2}" y="${
						y + h / 2 + 4
					}" text-anchor="middle" font-size="10" fill="#333" style="pointer-events:none;">${frappe.utils.escape_html(
						label
					)}</text>`;
				}
				y += h;
			});

			const freeSpace = Math.max(0, profile.columnHeight - runningTotal);
			if (freeSpace > 0) {
				const freeH = freeSpace * scale;
				svg += `<rect x="${x}" y="${y}" width="${w}" height="${freeH}" fill="url(#${hatchId})" stroke="#e3e8ea" />`;
				if (freeH >= 14) {
					svg += `<text x="${x + w / 2}" y="${
						y + freeH / 2 + 4
					}" text-anchor="middle" font-size="10" fill="#8d99a6" style="pointer-events:none;">${freeSpace}" free</text>`;
				}
			}

			const overTotal = runningTotal - profile.columnHeight;
			if (overTotal > 0) {
				svg += `<text x="${x + w / 2}" y="${
					y + 12
				}" text-anchor="middle" font-size="10" fill="#d33" font-weight="bold">+${overTotal}" over</text>`;
			}

			const isActiveSlot = opts.selectedSide === side && opts.selectedColumn === column;
			const frameStroke = isActiveSlot ? "#2490ef" : "#74808b";
			const frameStrokeWidth = isActiveSlot ? 2.5 : 1.5;
			svg += `<rect x="${x}" y="${labelHeight}" width="${w}" height="${columnHeightPx}" fill="none" stroke="${frameStroke}" stroke-width="${frameStrokeWidth}" />`;
			svg += `</g>`;
			x += w + gap;
		});

		sideX += sideWidths[sideIndex] + sideGap;
	});

	svg += `</svg>`;
	return svg;
}

function renderColumnSvg(profile, bins, opts) {
	opts = opts || {};
	if (profile.sides) return renderTowerSvg(profile, bins, opts);
	const scale = opts.scale || 6;
	const selectedColumn = opts.selectedColumn || null;
	const armedDeleteColumn = opts.armedDeleteColumn || null;
	const isVault = profile.equipmentType === "SmartVault";
	const hasAda = profile.adaMax !== null;
	const gap = 3;
	const maxColumns = maxColumnsFor(profile.equipmentType);
	// Only SmartSync's column count is user-adjustable (SmartLocker is always 1, SmartVault
	// is always 5) — the add/delete controls below only ever render for it.
	const canAddColumn =
		!opts.readOnly &&
		profile.equipmentType === "SmartSync" &&
		profile.columns < SMARTSYNC_MAX_COLUMNS;
	const canDeleteColumn =
		!opts.readOnly && profile.equipmentType === "SmartSync" && profile.columns > 1;
	let columnWidth = isVault ? 64 : 120; // fallback when no container width is known (e.g. print)
	if (opts.containerWidth && maxColumns > 1) {
		// Height is driven purely by scale (px/inch), completely independent of this, so
		// this can't distort bin proportions the way stretching the whole SVG via viewBox
		// did previously.
		const computed = Math.floor((opts.containerWidth - (maxColumns - 1) * gap) / maxColumns);
		columnWidth = Math.max(20, computed);
	}
	const grouped = groupByColumn(bins, profile.columns);
	// Unique per call: duplicate pattern ids across SVGs on one page break hatch fills in hidden SVGs.
	const hatchId = `ivm-hatch-${++_columnSvgSeq}`;

	const columnHeightPx = profile.columnHeight * scale;
	const labelHeight = 20;
	const columnBottom = labelHeight + columnHeightPx;
	// Overfull bins hang below the column frame; reserve room for the tallest overfull column.
	const maxOverPx = Math.max(
		0,
		...grouped.map(
			(colBins) => Math.max(0, binsTotalHeight(colBins) - profile.columnHeight) * scale
		)
	);

	// Reserve one extra column-sized slot for the "add column" button when one can still be added.
	const totalWidth =
		profile.columns * columnWidth +
		(profile.columns - 1) * gap +
		(canAddColumn ? gap + columnWidth : 0);
	const totalHeight = columnBottom + maxOverPx + 14 + (maxOverPx > 0 ? 12 : 0);

	let svg = `<svg class="ivm-column-svg" width="${totalWidth}" height="${totalHeight}" xmlns="http://www.w3.org/2000/svg">`;
	svg += `<defs><pattern id="${hatchId}" width="6" height="6" patternTransform="rotate(45)" patternUnits="userSpaceOnUse"><line x1="0" y1="0" x2="0" y2="6" stroke="#e3e8ea" stroke-width="2" /></pattern></defs>`;
	if (!opts.readOnly) {
		// The delete-column trash icon only appears on hover over its own column.
		svg += `<style>.ivm-column-trash{opacity:0;pointer-events:none;transition:opacity .15s ease;} .ivm-column-group:hover .ivm-column-trash{opacity:1;pointer-events:auto;}</style>`;
	}

	grouped.forEach((colBins, i) => {
		const x = i * (columnWidth + gap);
		const idx = i + 1;
		svg += `<g class="ivm-column-group" data-column="${idx}" style="cursor:pointer;">`;
		svg += `<text x="${
			x + columnWidth / 2
		}" y="12" text-anchor="middle" font-size="11" fill="#8d99a6">Column ${idx}</text>`;

		// y is the top edge of the next bin; bins stack from the top of the frame downward.
		let y = labelHeight;
		let runningTotal = 0;
		colBins.forEach((bin, pos) => {
			const size = parseInt(bin.bin_size, 10) || 0;
			const h = size * scale;
			runningTotal += size;
			// Bins past the column height are drawn in red, hanging below the frame.
			const isOver = runningTotal > profile.columnHeight;
			const isControlPanel = bin.bin_type === "Control Panel";
			const fill = isControlPanel ? "#fff8db" : isOver ? "#ffeded" : "#f4f5f6";
			const stroke = isOver ? "#d33" : "#d1d8dd";
			svg += `<rect x="${x}" y="${y}" width="${columnWidth}" height="${h}" fill="${fill}" stroke="${stroke}" stroke-width="1" style="cursor:pointer;" />`;
			if (h >= 14) {
				const label = isControlPanel
					? `Control Panel ${size}"`
					: bin.bin_number
					? `${bin.bin_number} - ${size}"`
					: `${size}"`;
				svg += `<text x="${x + columnWidth / 2}" y="${
					y + h / 2 + 4
				}" text-anchor="middle" font-size="10" fill="#333" style="pointer-events:none;">${frappe.utils.escape_html(
					label
				)}</text>`;
			}
			y += h;
		});

		// y now sits at the bottom edge of the last bin (at or beyond the frame bottom if overfull).
		const freeSpace = Math.max(0, profile.columnHeight - runningTotal);
		if (freeSpace > 0) {
			const freeH = freeSpace * scale;
			svg += `<rect x="${x}" y="${y}" width="${columnWidth}" height="${freeH}" fill="url(#${hatchId})" stroke="#e3e8ea" style="cursor:pointer;" />`;
			if (freeH >= 14) {
				svg += `<text x="${x + columnWidth / 2}" y="${
					y + freeH / 2 + 4
				}" text-anchor="middle" font-size="10" fill="#8d99a6" style="pointer-events:none;">${freeSpace}" free</text>`;
			}
		}

		const overTotal = runningTotal - profile.columnHeight;
		if (overTotal > 0) {
			svg += `<text x="${x + columnWidth / 2}" y="${
				y + 12
			}" text-anchor="middle" font-size="10" fill="#d33" font-weight="bold">+${overTotal}" over</text>`;
		}

		const isActiveColumn = selectedColumn === idx;
		const frameStroke = isActiveColumn ? "#2490ef" : "#74808b";
		const frameStrokeWidth = isActiveColumn ? 2.5 : 1.5;
		svg += `<rect x="${x}" y="${labelHeight}" width="${columnWidth}" height="${columnHeightPx}" fill="none" stroke="${frameStroke}" stroke-width="${frameStrokeWidth}" />`;

		if (hasAda) {
			const panelInColumn = colBins.some((b) => b.bin_type === "Control Panel");
			if (panelInColumn) {
				const adaY = labelHeight + profile.adaMax * scale;
				const adaLabel = `ADA ${profile.adaMax}"`;
				const adaLabelWidth = adaLabel.length * 5.5 + 6;
				svg += `<line x1="${x}" y1="${adaY}" x2="${
					x + columnWidth
				}" y2="${adaY}" stroke="#d33" stroke-width="1" stroke-dasharray="4,3" />`;
				svg += `<rect x="${x + columnWidth / 2 - adaLabelWidth / 2}" y="${
					adaY - 7
				}" width="${adaLabelWidth}" height="14" fill="#fff" opacity="0.85" />`;
				svg += `<text x="${x + columnWidth / 2}" y="${
					adaY + 3
				}" text-anchor="middle" font-size="9" fill="#d33">${adaLabel}</text>`;
			}
		}

		if (canDeleteColumn) {
			const tcx = x + columnWidth - 17;
			const tcy = labelHeight + 17;
			if (armedDeleteColumn === idx) {
				// Always visible (not hover-gated) and styled distinctly so a second click
				// reads unambiguously as "confirm delete", not "delete again".
				svg += `<g data-delete-column="${idx}" style="cursor:pointer;">`;
				svg += `<circle cx="${tcx}" cy="${tcy}" r="13.5" fill="#d33" stroke="#d33" stroke-width="1.2" />`;
				svg += `<text x="${tcx}" y="${
					tcy + 3
				}" text-anchor="middle" font-size="9" font-weight="bold" fill="#fff" style="pointer-events:none;">OK?</text>`;
				svg += `</g>`;
			} else {
				svg += `<g class="ivm-column-trash" data-delete-column="${idx}">`;
				svg += `<circle cx="${tcx}" cy="${tcy}" r="13.5" fill="#fff" stroke="#d33" stroke-width="1.2" />`;
				svg += `<line x1="${tcx - 2.25}" y1="${tcy - 7.5}" x2="${tcx + 2.25}" y2="${
					tcy - 7.5
				}" stroke="#d33" stroke-width="1.2" stroke-linecap="round" />`;
				svg += `<line x1="${tcx - 4.5}" y1="${tcy - 4.5}" x2="${tcx + 4.5}" y2="${
					tcy - 4.5
				}" stroke="#d33" stroke-width="1.2" stroke-linecap="round" />`;
				svg += `<rect x="${tcx - 4.5}" y="${
					tcy - 4.5
				}" width="9" height="9" rx="1.5" fill="none" stroke="#d33" stroke-width="1.1" />`;
				svg += `</g>`;
			}
		}

		svg += `</g>`;
	});

	if (canAddColumn) {
		const addX = profile.columns * (columnWidth + gap);
		const cx = addX + columnWidth / 2;
		const cy = labelHeight + columnHeightPx / 2;
		svg += `<g data-add-column="1" style="cursor:pointer;">`;
		svg += `<circle cx="${cx}" cy="${cy}" r="14" fill="#f4f5f6" stroke="#8d99a6" stroke-width="1.2" />`;
		svg += `<line x1="${cx - 7}" y1="${cy}" x2="${
			cx + 7
		}" y2="${cy}" stroke="#8d99a6" stroke-width="2" stroke-linecap="round" />`;
		svg += `<line x1="${cx}" y1="${cy - 7}" x2="${cx}" y2="${
			cy + 7
		}" stroke="#8d99a6" stroke-width="2" stroke-linecap="round" />`;
		svg += `<text x="${cx}" y="${
			cy + 26
		}" text-anchor="middle" font-size="10" fill="#8d99a6">Add Column</text>`;
		svg += `</g>`;
	}

	svg += `</svg>`;
	return svg;
}

Object.assign(window, { renderColumnSvg });
