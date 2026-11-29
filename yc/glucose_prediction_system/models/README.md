# 权重副本已移除

合并前这里放着 `classifier.pkl` / `regressor.pkl` / `xgb_model.pkl` 三份权重，
与 `all/models/` 下同名文件的 SHA-256 完全一致，且合并后已无任何代码引用。
保留第二份权重源容易让人误改、误加载，因此已删除。

**唯一权重目录：`all/models/`**，登记清单为 `all/models/manifest.json`
（服务启动前由 `all/model_registry.py` 校验哈希与大小）。

如确需恢复副本，直接从 `all/models/` 复制即可；但请以 manifest 为唯一依据，
并在更换权重后运行 `python tests/check_models.py --refresh` 同步登记。
