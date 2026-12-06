import type { ChannelVideoInsights } from './VideoInsights';

export type OfficePoint = { x: number; y: number };
export type Camera = { x: number; y: number; zoom: number };
export const overview: Camera = { x: 480, y: 300, zoom: 1 };
export function cameraTarget(point?: OfficePoint): Camera {
  const zoom = point ? 1.65 : 1;
  return point ? { x: Math.max(480 / zoom, Math.min(960 - 480 / zoom, point.x)),
    y: Math.max(300 / zoom, Math.min(600 - 300 / zoom, point.y - 32)), zoom } : { ...overview };
}
export function easeCamera(current: Camera, target: Camera, dt: number, still: boolean): Camera {
  const mix = still ? 1 : 1 - Math.exp(-7 * Math.max(0, dt));
  const next = { x: current.x + (target.x - current.x) * mix, y: current.y + (target.y - current.y) * mix,
    zoom: current.zoom + (target.zoom - current.zoom) * mix };
  // Clamp using the interpolated zoom too: easing towards an edge must never expose blank space.
  next.x = Math.max(480 / next.zoom, Math.min(960 - 480 / next.zoom, next.x));
  next.y = Math.max(300 / next.zoom, Math.min(600 - 300 / next.zoom, next.y));
  return next;
}
export function project(point: OfficePoint, camera: Camera): OfficePoint {
  return { x: (point.x - camera.x) * camera.zoom + 480, y: (point.y - camera.y) * camera.zoom + 300 };
}
export function unproject(point: OfficePoint, camera: Camera): OfficePoint {
  return { x: (point.x - 480) / camera.zoom + camera.x, y: (point.y - 300) / camera.zoom + camera.y };
}

export type OfficeMoment = { id: string; channel: 'histold' | 'shotsnip'; title: string; ratio: number; at: string };
/** Celebrate measured same-age outperformance, using the dashboard's own insights. */
export function officeMoments(insights: Partial<Record<'histold' | 'shotsnip', ChannelVideoInsights | null>> | null | undefined,
  now = Date.now()): OfficeMoment[] {
  return (['histold', 'shotsnip'] as const).flatMap(channel => {
    const data = insights?.[channel];
    const age = now - Date.parse(data?.checked_at ?? '');
    if (data?.status !== 'connected' || !Number.isFinite(age) || age < -300000 || age > 48 * 3600000) return [];
    return (data.breakouts ?? []).filter(video => Number.isFinite(video.ratio) && video.ratio >= 2 && video.typical > 0 && video.views >= 100)
      .map(video => ({ id: `spike:${channel}:${video.id}:${video.published ?? ''}`, channel, title: video.title,
        ratio: video.ratio, at: data.checked_at! }));
  }).sort((a, b) => b.ratio - a.ratio);
}
