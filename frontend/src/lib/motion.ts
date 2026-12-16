/**
 * Motion follows the person's `prefers-reduced-motion` (docs/contexts/frontend.md,
 * Rules; WCAG 2.2 SC 2.3.3). CSS animations and transitions stop under the
 * global rule in styles/index.css; what JavaScript moves asks here.
 */
export function prefersReducedMotion(): boolean {
  return typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/** The `behavior` for `scrollIntoView` and `scrollTo`: a jump under reduced motion, else smooth. */
export function scrollBehavior(): ScrollBehavior {
  return prefersReducedMotion() ? 'auto' : 'smooth'
}
