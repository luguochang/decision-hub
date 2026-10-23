# v3 Git 工作流

## 分支规则

- `v3/main`：v3 主干，只接受已经验收的任务，由架构师合并。
- `v3/<任务ID>-<短名>`：任务分支，例如 `v3/T-001-core-skeleton`。
- `archive/*`：历史存档分支，完成首次存档后只读，不作为新任务起点。

T-000 初始化是例外：用户已通过 Q-001 批准直接创建 v3/main 并提交初始化文件。用户随后要求旧产物存档不得阻塞主流程，因此 v3 从 `1f5a31d` 初始化；完整旧存档仍待完成，不能将分支指针当作完整存档。

所有操作在独立的 v3 工作区进行，不切换旧服务使用的目录。

## 任务流程

1. 从本地已更新的主干创建任务分支：

   ```powershell
   git switch v3/main
   git switch -c v3/T-XXX-name
   ```

2. 在 STATUS 自己的任务行追加 IN_PROGRESS 和开始时间，保留历史。
3. 按任务卡先写测试、再写实现，只修改允许路径，运行规定验收。
4. 按模板写 `docs/v3/reports/T-XXX.md`，保留命令、真实输出与已知问题。
5. 显式暂存具体文件后提交，可以多次提交：

   ```powershell
   git add -- path/to/file1 path/to/file2
   git commit -m "T-XXX: 一句话描述"
   ```

6. STATUS 自己的任务行追加 REVIEW 和结束时间，提交报告及状态。
7. ACCEPTED：架构师合并到 v3/main，删除任务分支，通知下一任务。
8. REJECTED：在原任务分支修复，重新验收、更新报告，再交 REVIEW。

执行者不自行 ACCEPTED 或合并。若用户另行批准调整推进顺序，将该指令记录在对应 Question / 报告，不能伪称前置任务完成。

## 提交信息

```text
<任务ID>: <一句话描述>

<可选的详细说明>
```

例如：`T-002: 实现按 known_at 查询特征记录`。

## 远端操作

按 Q-001 裁决，本轮不执行普通推送，交付本地分支、提交与报告；不依赖尚未配置的 upstream。后续如获明确推送授权，再执行普通 `git push -u origin v3/T-XXX-name`。

## 禁止操作

- 禁止强推、`git clean`、`--no-verify`、修改 Git 配置。
- 禁止 `git add .` 或 `git add -A`；历史存档使用已核对的具体路径清单。
- 禁止改写已推送提交，包括 `git commit --amend`。
- 禁止在有未提交工作时 `git reset --hard`。
- 初始化完成后禁止直接向 v3/main 提交。
- 禁止修改或删除已经完成存档的 archive 分支。
