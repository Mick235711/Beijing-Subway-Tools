const pending = new Set();
const boxes = new WeakMap();
let frame = null;

/** Measure all pending boxes before applying sizes to avoid repeated layouts */
function schedule(box) {
    pending.add(box);
    if (frame !== null) return;
    frame = requestAnimationFrame(() => {
        frame = null;
        const measurements = [...pending].filter(box => box.$el?.isConnected).map(box => [box, box.measure()]);
        pending.clear();
        for (const [box, side] of measurements) box.$el.style.setProperty('--tt-shape-side', `${side}px`);
    });
}

const observer = new ResizeObserver(entries => {
    for (const entry of entries) {
        const box = boxes.get(entry.target);
        if (box) schedule(box);
    }
});

export default {
    template: '<span><span ref="content" class="tt-shape-content"><slot /></span></span>',
    props: { circle: Boolean },
    /** Track intrinsic content size, including later font loading */
    mounted() {
        boxes.set(this.$refs.content, this);
        observer.observe(this.$refs.content);
        schedule(this);
    },
    /** Recheck dimensions after appearance changes */
    updated() {
        schedule(this);
    },
    /** Release observer references when a timetable or preview refreshes */
    beforeUnmount() {
        observer.unobserve(this.$refs.content);
        boxes.delete(this.$refs.content);
        pending.delete(this);
    },
    methods: {
        /** Include padding and borders while keeping every content corner inside a circle */
        measure() {
            const content = this.$refs.content.getBoundingClientRect();
            const style = getComputedStyle(this.$el);
            const number = name => parseFloat(style[name]) || 0;
            const horizontal = number('paddingLeft') + number('paddingRight') +
                number('borderLeftWidth') + number('borderRightWidth');
            const vertical = number('paddingTop') + number('paddingBottom') +
                number('borderTopWidth') + number('borderBottomWidth');
            const side = this.circle ? Math.hypot(content.width, content.height) + Math.max(horizontal, vertical) :
                Math.max(content.width + horizontal, content.height + vertical);
            return Math.ceil(Math.max(side, number('minWidth'), number('minHeight')));
        },
    },
};
