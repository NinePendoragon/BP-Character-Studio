# 上线反馈收件箱

1. 新建专用私有 GitHub 仓库，创建默认分支，启用 Issues 和 Actions。把本目录的 feedback-issue.yml 放进该仓库的 .github/workflows/ 目录并提交。每个 ZIP 会保存在 reports/ 下，工作流在 Issues 中创建下载入口。
2. 在 wrangler.jsonc 的 FEEDBACK_REPO 填入 owner/repo。创建仅限这个私有仓库、具备 Contents 读写权限的 fine-grained personal access token。工作流使用 GitHub Actions 自身的 Issues 权限。
3. 在本目录运行下列命令，登录 Cloudflare，部署并通过交互式输入保存令牌。

   ```sh
   npx wrangler@4 login
   npx wrangler@4 deploy
   npx wrangler@4 secret put GITHUB_TOKEN
   ```

4. 在工具目录的 feedback-config.json 中填写部署地址，例如 `{"endpoint":"https://bp-character-feedback.<你的子域>.workers.dev/feedback"}`，然后按现有流程打包。此文件只包含接收地址。
5. 用测试存档发送一条反馈，在私有仓库的 Issues 查看编号对应的附件。若 Actions 未成功运行，用同一编号在 reports/ 找到 ZIP，并查看工作流日志。

收到编号表示 ZIP 已存入私有仓库。每个 ZIP 上限为 5 MiB。存档由用户逐次选择是否附上。附件会进入 Git 历史，请保持仓库私有并限制成员访问。
