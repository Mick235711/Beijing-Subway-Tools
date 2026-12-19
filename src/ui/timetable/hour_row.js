const pending = new Set();
let frame = null;

/** Split departures by their actual horizontal wrapping order */
function visualLines(tokens) {
    const lines = [];
    let right = Infinity;
    for (const token of tokens) {
        if (token.left < right - 0.5) lines.push([]);
        lines[lines.length - 1].push(token);
        right = token.right;
    }
    return lines;
}

/** Give each visual line shared space above and below minute text and its first-row hour */
export function planAlignment(sides, hour) {
    const lines = sides.map(visualLines);
    const extents = [];
    const include = (index, item) => {
        extents[index] ??= { above: 0, below: 0 };
        extents[index].above = Math.max(extents[index].above, item.above);
        extents[index].below = Math.max(extents[index].below, item.below);
    };
    for (const side of lines) side.forEach((line, index) => line.forEach(item => include(index, item)));
    if (hour) include(0, hour);
    return {
        tokens: lines.flatMap(side => side.flatMap((line, index) => line.map(item => ({
            item,
            top: extents[index].above - item.above,
            bottom: extents[index].below - item.below,
        })))),
        hourTop: hour ? extents[0].above - hour.above : 0,
    };
}

/** Batch geometry reads before writing any row's alignment margins */
function schedule(row) {
    pending.add(row);
    if (frame !== null) return;
    frame = requestAnimationFrame(() => {
        frame = null;
        const measurements = [...pending].filter(row => row.$el?.isConnected).map(row => [row, row.measure()]);
        pending.clear();
        for (const [row, plan] of measurements) if (plan) row.apply(plan);
    });
}

/** Avoid resize loops from writing unchanged subpixel measurements */
function setOffset(element, name, offset) {
    const value = `${Math.round(Math.max(0, offset) * 64) / 64}px`;
    if (element.style.getPropertyValue(name) !== value) element.style.setProperty(name, value);
}

export default {
    template: '<div><slot /></div>',
    /** Track wrapping, font changes and asynchronously sized enclosures */
    mounted() {
        this.observer = new ResizeObserver(() => schedule(this));
        this.mutations = new MutationObserver(() => this.watch());
        this.mutations.observe(this.$el, { childList: true, subtree: true });
        this.watch();
    },
    /** Track replacement departure and hour elements after Vue updates */
    updated() {
        this.watch();
    },
    /** Release pending work and observers when the hour is removed */
    beforeUnmount() {
        this.observer.disconnect();
        this.mutations.disconnect();
        pending.delete(this);
    },
    methods: {
        /** Observe both line widths and the intrinsic text and enclosure heights */
        watch() {
            this.observer.disconnect();
            this.observer.observe(this.$el);
            for (const element of this.$el.querySelectorAll('.tt-departures, .tt-token, .tt-time-text')) {
                this.observer.observe(element);
            }
            schedule(this);
        },
        /** Measure intrinsic ascent and descent without including previous alignment margins */
        measure() {
            if (!this.$el.getBoundingClientRect().width) return null;
            const sides = [...this.$el.querySelectorAll(':scope > .tt-departures')].map(side =>
                [...side.children].map(element => {
                    const label = element.querySelector('.tt-time-text');
                    if (!label) return null;
                    const box = element.getBoundingClientRect();
                    const text = label.getBoundingClientRect();
                    const center = text.top + text.height / 2;
                    return { element, left: box.left, right: box.right, above: center - box.top, below: box.bottom - center };
                }));
            if (sides.some(side => side.includes(null))) return null;
            const hour = this.$el.querySelector(':scope > .tt-hour');
            let hourSize = null;
            if (hour) {
                const label = hour.querySelector('.tt-time-text');
                if (!label) return null;
                const box = hour.getBoundingClientRect();
                const text = label.getBoundingClientRect();
                const center = text.top + text.height / 2;
                if (hour.classList.contains('tt-shape')) {
                    hourSize = { above: center - box.top, below: box.bottom - center };
                } else {
                    const content = hour.querySelector('.tt-hour-text').getBoundingClientRect();
                    const style = getComputedStyle(hour);
                    const offset = parseFloat(hour.style.getPropertyValue('--tt-hour-top')) || 0;
                    hourSize = {
                        above: center - box.top - offset,
                        below: content.bottom - center + (parseFloat(style.paddingBottom) || 0) +
                            (parseFloat(style.borderBottomWidth) || 0),
                    };
                }
            }
            return { ...planAlignment(sides, hourSize), hour };
        },
        /** Preserve enclosure geometry while aligning all tokens in each visual line */
        apply(plan) {
            for (const { item, top, bottom } of plan.tokens) {
                setOffset(item.element, '--tt-token-top', top);
                setOffset(item.element, '--tt-token-bottom', bottom);
            }
            if (plan.hour) setOffset(plan.hour, '--tt-hour-top', plan.hourTop);
        },
    },
};
