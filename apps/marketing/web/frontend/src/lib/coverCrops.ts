/** Derive the share tile from the exact pixels shown in the WeChat banner. */
export function drawCoverCrops(image: HTMLImageElement, banner: HTMLCanvasElement, square: HTMLCanvasElement) {
  const width = image.naturalWidth
  const height = image.naturalHeight
  const cropHeight = Math.min(height, width / 2.35)
  const cropWidth = cropHeight * 2.35
  banner.width = 1880
  banner.height = square.width = square.height = 800
  const wide = banner.getContext('2d')
  const tile = square.getContext('2d')
  if (!wide || !tile || !cropHeight) throw Error('无法预览裁切')
  wide.drawImage(image, (width - cropWidth) / 2, (height - cropHeight) / 2, cropWidth, cropHeight, 0, 0, 1880, 800)
  tile.drawImage(banner, 540, 0, 800, 800, 0, 0, 800, 800)
}
