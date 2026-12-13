export type ScanRect = { x: number; y: number; width: number; height: number };
export type StableRead = { code: string; hits: number; firstAt: number; lastAt: number };

/** Map the visible guide to source pixels when the preview uses object-fit: cover. */
export function sourceRegion(sourceWidth: number, sourceHeight: number, viewWidth: number, viewHeight: number,
  guide: ScanRect): ScanRect {
  if (Math.min(sourceWidth, sourceHeight, viewWidth, viewHeight) <= 0)
    return { x: 0, y: 0, width: sourceWidth, height: sourceHeight };
  const scale = Math.max(viewWidth / sourceWidth, viewHeight / sourceHeight);
  const visibleWidth = viewWidth / scale;
  const visibleHeight = viewHeight / scale;
  const offsetX = (sourceWidth - visibleWidth) / 2;
  const offsetY = (sourceHeight - visibleHeight) / 2;
  const marginX = visibleWidth * .025;
  const marginY = visibleHeight * .025;
  const x = Math.max(0, Math.floor(offsetX + guide.x / scale - marginX));
  const y = Math.max(0, Math.floor(offsetY + guide.y / scale - marginY));
  const right = Math.min(sourceWidth, Math.ceil(offsetX + (guide.x + guide.width) / scale + marginX));
  const bottom = Math.min(sourceHeight, Math.ceil(offsetY + (guide.y + guide.height) / scale + marginY));
  return { x, y, width: Math.max(1, right - x), height: Math.max(1, bottom - y) };
}

/** A single good frame is not enough: keep sightings across brief focus misses. */
export function observeCode(previous: StableRead | null, code: string, at: number): StableRead {
  if (previous?.code === code && at - previous.lastAt <= 1100)
    return { ...previous, hits: previous.hits + 1, lastAt: at };
  return { code, hits: 1, firstAt: at, lastAt: at };
}

export function recentlyAdded(previous: { code: string; at: number }, code: string, at: number) {
  return previous.code === code && at - previous.at < 2500;
}
