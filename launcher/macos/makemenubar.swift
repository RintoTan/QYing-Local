// 菜单栏（Finder 顶栏）图标：清影 logo 原形的灰调版（保留右下角的球）
// 结构同 static/logo.svg：圆角方块（31%）渐变 + 右下圆形日轮；灰调：方块 #141416→#6A6A6C，日轮 #F2F2F2→#DCDCDC。
// 用真实灰度图（isTemplate=false），在浅色/深色菜单栏上都能看到深块 + 亮球。
import AppKit
import CoreGraphics

func col(_ r: CGFloat, _ g: CGFloat, _ b: CGFloat) -> CGColor { CGColor(red: r/255, green: g/255, blue: b/255, alpha: 1) }

func render(_ px: Int, _ outPath: String, _ inverted: Bool) {
    let S = CGFloat(px)
    let cs = CGColorSpaceCreateDeviceRGB()
    let ctx = CGContext(data: nil, width: px, height: px, bitsPerComponent: 8, bytesPerRow: 0,
                        space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    ctx.setAllowsAntialiasing(true); ctx.setShouldAntialias(true)
    ctx.translateBy(x: 0, y: S); ctx.scaleBy(x: 1, y: -1)
    let k = S / 18.0
    let box = CGRect(x: 1.25 * k, y: 1.25 * k, width: 15.5 * k, height: 15.5 * k)
    let radius = box.width * 0.31
    ctx.saveGState()
    ctx.addPath(CGPath(roundedRect: box, cornerWidth: radius, cornerHeight: radius, transform: nil))
    ctx.clip()
    // 方块灰阶渐变（左上深 → 右下浅）；深色菜单栏用反相：左上亮 → 右下灰（仍看得出是同一 logo）
    let sq: [CGColor] = inverted
        ? [col(242,242,244), col(196,197,201), col(128,130,136)]
        : [col(18,18,20), col(58,58,60), col(106,106,108)]
    let bg = CGGradient(colorsSpace: cs, colors: sq as CFArray, locations: [0, 0.55, 1])!
    ctx.drawLinearGradient(bg, start: CGPoint(x: box.minX, y: box.minY), end: CGPoint(x: box.maxX, y: box.maxY), options: [])
    // 右下日轮（保留在画面里，不挖空）
    let cr = box.width * 0.31
    let c = CGPoint(x: box.minX + box.width * 0.92, y: box.minY + box.height * 0.92)
    let ballRect = CGRect(x: c.x - cr, y: c.y - cr, width: cr * 2, height: cr * 2)
    ctx.saveGState()
    ctx.addEllipse(in: ballRect); ctx.clip()
    let bcols: [CGColor] = inverted
        ? [col(38,39,44), col(22,23,26)]
        : [col(250,250,250), col(214,214,216)]
    let fg = CGGradient(colorsSpace: cs, colors: bcols as CFArray, locations: [0, 1])!
    ctx.drawLinearGradient(fg, start: CGPoint(x: ballRect.minX, y: ballRect.minY), end: CGPoint(x: ballRect.maxX, y: ballRect.maxY), options: [])
    ctx.restoreGState()
    ctx.restoreGState()
    let img = ctx.makeImage()!
    try! NSBitmapImageRep(cgImage: img).representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: outPath))
}

let outDir = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "/tmp"
render(18, outDir + "/menubar.png", false)
render(36, outDir + "/menubar@2x.png", false)
render(54, outDir + "/menubar@3x.png", false)
render(18, outDir + "/menubar_inv.png", true)
render(36, outDir + "/menubar_inv@2x.png", true)
render(54, outDir + "/menubar_inv@3x.png", true)
print("menubar icons ->", outDir)
