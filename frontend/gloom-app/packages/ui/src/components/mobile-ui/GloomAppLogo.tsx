import type { GloomAppLogoProps } from "@/components/mobile-ui/contract.js";
import { cn } from "@/components/lib/utils.js";
import appLogoUrl from "@/assets/natsum-product-logo.svg";

/**
 * 桌面端标题栏左上角同款应用 logo（将原 Z 字形旋转为 N，保留底色）。
 * 装饰性图片：调用方负责在旁边给出可读的品牌文字，避免屏幕阅读器重复朗读。
 */
export function GloomAppLogo({ className }: GloomAppLogoProps) {
  return (
    <img
      src={appLogoUrl}
      alt=""
      aria-hidden="true"
      draggable={false}
      // 稳定的测试/E2E 钩子：打包器可能把 SVG 内联为 data URL，不能靠文件名断言。
      data-app-logo="gloom"
      className={cn("shrink-0 select-none object-contain", className)}
    />
  );
}
