/** Illustration for the landing page: a build trace at full width. */
const HEIGHTS = [
  62, 55, 70, 48, 66, -58, 52, 45, 74, 60, 41, 57, -34, -72, 63, 50, 46, 82, 71, 54, 49, 43, 58, 65,
  47, 39, 52, -46, 44, 60, 55, 40, 36, 68, 51, 45, 42, 38, 57, 48, -61, 53, 41, 37, 46, 34, 43, 100,
]

export function HeroTrace() {
  return (
    <figure className="space-y-4">
      <div
        role="img"
        aria-label="Example build history. Most builds rise above a line, and a few failed ones hang below it."
        className="relative flex h-56 gap-[3px] sm:h-72 sm:gap-1.5"
      >
        <span className="absolute inset-x-0 top-[70%] h-px bg-input" />
        {HEIGHTS.map((height, index) => (
          <span
            key={index}
            className={index % 2 ? "h-full flex-1" : "hidden h-full flex-1 sm:block"}
          >
            <span className="flex h-[70%] items-end">
              {height > 0 && (
                <span
                  className={`w-full origin-bottom animate-bar rounded-t-[3px] ${
                    index === HEIGHTS.length - 1 ? "bg-primary" : "bg-success"
                  }`}
                  style={{ height: `${height}%`, animationDelay: `${index * 14}ms` }}
                />
              )}
            </span>
            <span className="flex h-[30%] items-start">
              {height < 0 && (
                <span
                  className="w-full origin-top animate-bar rounded-b-[3px] bg-failure"
                  style={{ height: `${-height}%`, animationDelay: `${index * 14}ms` }}
                />
              )}
            </span>
          </span>
        ))}
      </div>
      <figcaption className="text-sm text-muted-foreground">
        An example of a project&apos;s build history. Taller bars took longer, and failed builds
        hang below the line. The last bar is the live one.
      </figcaption>
    </figure>
  )
}
