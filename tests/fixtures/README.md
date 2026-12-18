# tests/fixtures

上传与接口边界测试素材的生成脚本（对应《测试数据需求清单》TD-06、TD-08、TD-09）。

## 用法

```bash
pip install pillow
python tests/fixtures/generate_upload_fixtures.py --clean
```

- 默认输出到 `tests/fixtures/out/`（已在 `.gitignore` 忽略，**生成的图片与文件不提交 Git**）；
- 运行后输出 `out/manifest.json`，记录每个文件的用途、TD 编号、字节数与尺寸，供接口自动化用例引用；
- 素材内容全部由脚本构造，不含任何真实作品照片或第三方藏品图片。

## 覆盖项

| TD 编号 | 素材 | 用途 |
|---------|------|------|
| TD-06 | `raw_4_9MB.jpg` / `raw_5_0MB.jpg` / `raw_5_1MB.jpg` | 页面层 5MB 上下边界（4.9/5.0/5.1MB 原图，体积类文件在 JPEG EOI 后补零到精确字节数） |
| TD-06 | `compressed_0_9MB.jpg` / `over_1MB.jpg` | 服务端层 1MB 上下边界（≤1MB 通过；>1MB 返回 400/`40003`） |
| TD-06 | `sample.gif` / `sample.bmp` / `sample.webp` | 非白名单格式拒绝、白名单格式正常样本 |
| TD-06 | `fake_jpg.jpg` / `corrupted.jpg` | 扩展名伪装、截断损坏文件 |
| TD-08 | `dim_255x255.png` / `dim_256x256.png` | 最小边 256 边界外/内 |
| TD-08 | `dim_8192x1024.png` / `dim_1024x8192.png` / `dim_8193x1024.png` | 宽高 8192 边界内/外 |
| TD-08 | `dim_8000x5200_41m.png` | 总像素 4160 万 > 4000 万，应拒绝 |
| TD-09 | `exif_gps_device.jpg` | 含 Make/Model/Software/DateTime 与 GPS 的合法 JPEG，用于验证上传清洗与 EXIF 清除 |

## 备注

- 生产/测试环境的真实上传阈值以接口规范与需求文档为准；如阈值调整，请同步修改脚本中的目标字节数；
- Pillow 仅作为测试侧工具依赖，不加入后端运行时依赖；CI 不执行本脚本（素材只在需要跑接口/UI 测试的环境生成）。
