# 公司标志

`company-logo.png` 为星云科技网站页头使用的原始透明PNG，按原始字节保存；应用仅在显示时按DPI等比缩放，不重绘、改色或附加品牌文字。

- 来源页面：https://www.xyunx.com/
- 原始图片：https://www.xyunx.com/wp-content/uploads/2025/05/cropped-星云科技logo.png
- 核对日期：2026-12-09

标志随离线桌面包分发，运行时不访问网站。

## 实验性误差预警

`rules_v2.json` 供历史对照。当前实现使用 `rules_v3.json`，同时校验 `rules_v3_evidence.json` 中的分级证据。两者指纹不匹配时不启用越界等级。预警不能用于真实飞行安全判定。详见[技术验收](../../docs/REVIEW_V3.md)。
