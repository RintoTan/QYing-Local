// 生成 macOS 应用图标（1024×1024 PNG，透明背景，Big Sur 风格圆角 + 品牌渐变 + 橙色圆）
import AppKit
import CoreGraphics

let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "/tmp/qying_icon.png"
let S: CGFloat = 1024
let cs = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(data: nil, width: Int(S), height: Int(S), bitsPerComponent: 8, bytesPerRow: 0,
                    space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
// 留白（macOS 图标网格：824 内容）
let inset: CGFloat = 84
let box = CGRect(x: inset, y: inset, width: S - inset * 2, height: S - inset * 2)
let radius: CGFloat = box.width * 0.31

// 圆角矩形路径（CoreGraphics 原点在左下）
let path = CGPath(roundedRect: box, cornerWidth: radius, cornerHeight: radius, transform: nil)
ctx.saveGState()
ctx.addPath(path); ctx.clip()
let colors = [CGColor(red: 22/255, green: 23/255, blue: 27/255, alpha: 1),
              CGColor(red: 22/255, green: 23/255, blue: 27/255, alpha: 1),
              CGColor(red: 255/255, green: 90/255, blue: 42/255, alpha: 1)] as CFArray
let locs: [CGFloat] = [0, 0.45, 1]
let grad = CGGradient(colorsSpace: cs, colors: colors, locations: locs)!
ctx.drawLinearGradient(grad, start: CGPoint(x: box.minX, y: box.maxY), end: CGPoint(x: box.maxX, y: box.minY), options: [])
// 右下橙色日轮
let r: CGFloat = box.width * 0.31
let c = CGPoint(x: box.minX + box.width * 0.92, y: box.minY + box.height * 0.08)  // 图像坐标 y 向下 → 底部
ctx.setFillColor(CGColor(red: 255/255, green: 90/255, blue: 42/255, alpha: 1))
ctx.fillEllipse(in: CGRect(x: c.x - r, y: c.y - r, width: r * 2, height: r * 2))
ctx.restoreGState()

let img = ctx.makeImage()!
let rep = NSBitmapImageRep(cgImage: img)
let data = rep.representation(using: .png, properties: [:])!
try! data.write(to: URL(fileURLWithPath: out))
print("icon ->", out)
