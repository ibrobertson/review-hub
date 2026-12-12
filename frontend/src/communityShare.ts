import type { CommunitySeed, ReviewDetailPayload, ShareableMedia } from './types'

/** Review items that can be posted to the Community Hub. */
export function isShareableKind(m: { kind: string; filename: string }): boolean {
  return (
    ['image', 'video', 'audio', 'markdown', 'code'].includes(m.kind) ||
    (m.kind === 'model3d' && m.filename.toLowerCase().endsWith('.glb'))
  )
}

/** Everything in a review that the composer can attach: media, attachments and drawn redlines. */
export function shareablesFor(data: Pick<ReviewDetailPayload, 'media' | 'attachments' | 'redlines'>): ShareableMedia[] {
  return [
    ...[...data.media, ...data.attachments].filter(isShareableKind).map((m) => ({
      id: m.id,
      source: 'media' as const,
      filename: m.filename,
      kind: m.kind,
      thumb_url: m.kind === 'image' || m.kind === 'video' ? m.thumb_url : '',
    })),
    ...data.redlines
      .filter((rl) => rl.image_url)
      .map((rl) => ({
        id: rl.id,
        source: 'redline' as const,
        filename: `Redline · ${rl.media_filename}`,
        kind: 'image',
        thumb_url: rl.image_url,
      })),
  ]
}

/** Composer seed for sharing `selected` (keys like media:12 / redline:3) from a review. */
export function communitySeedFor(
  data: Pick<ReviewDetailPayload, 'review' | 'media' | 'attachments' | 'redlines'>,
  projectName: string,
  selected: string[],
  caption = '',
): CommunitySeed {
  const usefulCaption = caption && !/^attached file$/i.test(caption.trim()) ? caption.trim() : ''
  return { title: data.review.title, game: projectName, body: usefulCaption, reviewMedia: shareablesFor(data), selected }
}
