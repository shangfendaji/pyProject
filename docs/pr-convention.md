# PR 规范

代码改完后、合并进 `main` 之前，用 Pull Request（PR）提交改动。本规范定义 PR 的标题、正文和协作流程。

## 标题

沿用提交规范的中文简式：`<类型>: <描述>`。

例如：

- `新增: 爬虫模块`
- `修复: 可视化图表坐标轴错位`
- `重构: 拆分数据处理函数`

类型表见 [docs/commit-convention.md](commit-convention.md)。

## 正文

正文固定包含下面五块，缺一不可：

### 1. 做了什么

一两句概述这次改动的内容。

### 2. 为什么

背景或要解决的问题。可引用 issue 或 spec 文件，例如「解决 #12」或「实现 docs/specs/<仓库名>/爬虫.md」。

### 3. 怎么验证

怎么运行、怎么确认改动有效，给出命令或操作步骤。

### 4. 测试 / 自检

跑了什么测试、结果如何；没有测试就写手动验证结果。

### 5. 关联项

关联的 issue / spec，用 GitHub 语法：

- 关闭 issue：`Closes #12`、`Resolves #12`
- 实现本地 spec：`实现 docs/specs/<仓库名>/<名称>.md`

## 协作流程

1. 在自己的功能分支上开发（见 [docs/commit-convention.md](commit-convention.md) 的分支约定）。
2. 一个 PR 只做一件事，与提交粒度一致。
3. 推送分支，在 GitHub 发起 PR。
4. 至少一名队友 review 通过后才能合并（期末项目 1 人即可）。
5. 合并前先 `git pull` 同步 `main`，解决冲突，确认本地能跑通。
6. 合并后删除功能分支。

## 示例

```
标题：新增: 爬虫模块

## 做了什么
实现目标网站的列表页与详情页爬取。

## 为什么
项目需要基础数据，列表页和详情页是数据来源。

## 怎么验证
python -m src.crawler.spider --site example.com

## 测试 / 自检
本地跑通，成功抓取 20 条数据，无报错。

## 关联项
实现 docs/specs/shangfendaji/爬虫.md
```
