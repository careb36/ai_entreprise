/**
 * Every value here reads a design token of src/styles/tokens.css, so a theme
 * is a set of CSS variables and the utilities never change with it.
 *
 * A colour is `color-mix()` over its variable: Tailwind 3 fills in the
 * opacity (`bg-surface/80`) exactly as Tailwind 4 does with `@theme` colours,
 * and the variable holds a plain colour that `@theme` can take as it is.
 *
 * @type {import('tailwindcss').Config}
 */
const color = name => `color-mix(in srgb, var(--color-${name}) calc(<alpha-value> * 100%), transparent)`

// The type scale (tokens.css): six steps, never below 12px. Tailwind's own
// sizes are replaced, not extended, so a size outside the scale does not exist.
const fontSize = Object.fromEntries(
  ['xs', 'sm', 'base', 'md', 'lg', 'xl'].map(step => [step, [`var(--text-${step})`, { lineHeight: `var(--text-${step}--line-height)` }]]),
)

// Tailwind's spacing keys, each a multiple of the 4px grid (--spacing).
const spacing = Object.fromEntries([
  ['px', '1px'],
  ...[0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 5, 6, 7, 8, 9, 10, 11, 12, 14, 16, 20, 24, 28, 32, 36, 40, 44, 48, 52, 56, 60, 64, 72, 80, 96]
    .map(n => [String(n), n === 0 ? '0px' : `calc(var(--spacing) * ${n})`]),
])

module.exports = {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  theme: {
    fontSize,
    spacing,
    extend: {
      colors: {
        // Semantic roles (tokens.css).
        canvas: { DEFAULT: color('canvas'), subtle: color('canvas-subtle') },
        surface: {
          DEFAULT: color('surface'),
          raised: color('surface-raised'),
          hover: color('surface-hover'),
          // The older numbered names, kept working on the same roles.
          950: color('canvas'),
          900: color('surface'),
          800: color('surface-raised'),
          750: color('surface-hover'),
          700: color('border'),
          600: color('border-strong'),
        },
        border: { DEFAULT: color('border'), strong: color('border-strong') },
        fg: {
          DEFAULT: color('fg'),
          muted: color('fg-muted'),
          subtle: color('fg-subtle'),
          'on-emphasis': color('fg-on-emphasis'),
        },
        accent: {
          DEFAULT: color('accent'),
          emphasis: color('accent-emphasis'),
          'emphasis-hover': color('accent-emphasis-hover'),
          subtle: color('accent-subtle'),
        },
        ...Object.fromEntries(['success', 'warning', 'danger', 'info', 'neutral'].map(tone => [tone, {
          DEFAULT: color(tone),
          subtle: color(`${tone}-subtle`),
          emphasis: color(`${tone}-emphasis`),
          ...(tone === 'danger' ? { 'emphasis-hover': color('danger-emphasis-hover') } : {}),
        }])),
        focus: color('focus-ring'),
        // A chart's series (tokens.css): stepped per theme, never a hex in the SVG.
        chart: { 1: color('chart-1'), 2: color('chart-2') },
        status: {
          success: color('success'),
          online:  color('success'),
          warning: color('warning'),
          error:   color('danger'),
          info:    color('info'),
          neutral: color('neutral'),
        },
        // A priority's dot wears the tone of its badge (`.badge-priority-*`).
        priority: {
          critical: color('danger'),
          high:     color('warning'),
          medium:   color('info'),
          low:      color('neutral-emphasis'),
        },
      },
      // Markdown (`prose`) in the theme's text colours: one set for both themes,
      // so no view needs `prose-invert`.
      typography: {
        DEFAULT: {
          css: {
            '--tw-prose-body': 'var(--color-fg)',
            '--tw-prose-headings': 'var(--color-fg)',
            '--tw-prose-lead': 'var(--color-fg-muted)',
            '--tw-prose-links': 'var(--color-accent)',
            '--tw-prose-bold': 'var(--color-fg)',
            '--tw-prose-counters': 'var(--color-fg-muted)',
            '--tw-prose-bullets': 'var(--color-border-strong)',
            '--tw-prose-hr': 'var(--color-border)',
            '--tw-prose-quotes': 'var(--color-fg)',
            '--tw-prose-quote-borders': 'var(--color-border-strong)',
            '--tw-prose-captions': 'var(--color-fg-muted)',
            '--tw-prose-kbd': 'var(--color-fg)',
            '--tw-prose-code': 'var(--color-fg)',
            '--tw-prose-pre-code': 'var(--color-fg)',
            '--tw-prose-pre-bg': 'var(--color-canvas)',
            '--tw-prose-th-borders': 'var(--color-border-strong)',
            '--tw-prose-td-borders': 'var(--color-border)',
          },
        },
      },
      // A bare `border` takes the decorative border colour, not Tailwind's gray-200.
      borderColor: { DEFAULT: color('border') },
      ringColor: { DEFAULT: color('focus-ring') },
      fontFamily: {
        sans: ['var(--font-sans)'],
        mono: ['var(--font-mono)'],
      },
      boxShadow: {
        sm:        'var(--shadow-sm)',
        md:        'var(--shadow-md)',
        raised:    'var(--shadow-raised)',
        'card':    'var(--shadow-sm)',
        'card-md': 'var(--shadow-md)',
        'glow':    '0 0 20px -4px rgb(99 102 241 / 0.4)',
      },
      borderRadius: {
        xs:      'var(--radius-xs)',
        DEFAULT: 'var(--radius-sm)',
        sm:      'var(--radius-sm)',
        md:      'var(--radius-md)',
        lg:      'var(--radius-lg)',
        xl:      'var(--radius-xl)',
        'card':  'var(--radius-lg)',
      },
      animation: {
        'pulse-slow': 'pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'fade-in':    'fadeIn 0.2s ease-out',
        'slide-up':   'slideUp 0.25s ease-out',
        'slide-in':   'slideIn 0.2s ease-out',
      },
      keyframes: {
        fadeIn:  { from: { opacity: '0' }, to: { opacity: '1' } },
        slideUp: { from: { opacity: '0', transform: 'translateY(8px)' },  to: { opacity: '1', transform: 'translateY(0)' } },
        slideIn: { from: { opacity: '0', transform: 'translateX(12px)' }, to: { opacity: '1', transform: 'translateX(0)' } },
      },
      screens: {
        'xs': '475px',
      },
    },
  },
  plugins: [require('@tailwindcss/typography')],
}
