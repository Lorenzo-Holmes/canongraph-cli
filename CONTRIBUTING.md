# 为 CanonGraph 贡献

感谢你改进 CanonGraph。项目以可复现构建、证据可追溯和低误报为优先级。

## 开始之前

1. 缺陷和小型文档修正可直接提交；较大的语义、Schema 或插件变更请先发起 Issue 或 RFC。
2. 开发环境需要 Python 3.11 或更高版本。
3. 安装开发依赖后运行完整测试：`python -m pytest`。
4. 运行 Harbor-9 夹具，确认预期诊断没有意外增减。

## 变更要求

- 新增诊断规则必须附带至少一个通过用例、一个失败用例和一个分支隔离用例。
- Schema 变更必须说明兼容性、迁移方式，并同步更新 `docs/SPEC.md`。
- 诊断 code 和 fingerprint 输入属于公共兼容面，不得无迁移说明地改名。
- AI 适配器只能产生 Proposal，不能绕过审核直接修改 Canon。
- 不提交模型密钥、私人原稿、未获许可的数据集或不可重建的构建产物。
- 用户可见文字和文档优先使用清晰、具体、可执行的表达。

## 提交与签署

提交信息使用祈使句并聚焦一个逻辑变更。项目使用 Developer Certificate of Origin 1.1；提交时加入签署：

```text
Signed-off-by: Your Name <you@example.com>
```

使用 `git commit -s` 可自动添加。签署表示你有权按项目许可证贡献该内容。

## Pull Request 清单

- [ ] 测试通过且没有依赖工作区外状态；
- [ ] 新行为有 golden case 或属性测试；
- [ ] 文档、Schema 与示例已同步；
- [ ] 构建哈希在相同输入下稳定；
- [ ] 未审核 Proposal 不影响构建；
- [ ] 提交均带 DCO 签署。
