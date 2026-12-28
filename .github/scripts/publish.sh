#!/usr/bin/env bash
set -euo pipefail

if [[ "$GITHUB_EVENT_NAME" == workflow_dispatch && "$GITHUB_REF" == refs/heads/main &&
      "${PUBLISH:-false}" == true && "$COMMIT" == "$GITHUB_SHA" ]]; then
  manual=true
elif [[ "$GITHUB_EVENT_NAME" == push && "$GITHUB_REF" == "refs/tags/$TAG" ]]; then
  manual=false
else
  echo "Publication requires a tag push or an explicit publish run on main." >&2
  exit 1
fi

cd dist
sha256sum --check SHA256SUMS

if [[ "$manual" == true ]]; then
  tag_exists=$(gh api "repos/$GH_REPO/git/matching-refs/tags/$TAG" |
    jq -r 'any(.[]; .ref == ("refs/tags/" + env.TAG))')
  if [[ "$tag_exists" == false ]]; then
    gh api --method POST "repos/$GH_REPO/git/refs" -f ref="refs/tags/$TAG" -f sha="$COMMIT" >/dev/null
  fi
fi

# Resolve both lightweight and annotated tags to the commit actually built.
sha=$(gh api "repos/$GH_REPO/commits/refs/tags/$TAG" --jq '.sha')
if [[ "$sha" != "$COMMIT" ]]; then
  echo "Tag $TAG resolves to $sha, expected $COMMIT." >&2
  exit 1
fi

build_note="三个平台均启用 Official Build、ThinLTO 和 Chromium 对应平台的 PGO 数据，主库保留默认的 O0 链接级别。"
if [[ -n "${REPACK_FROM:-}" ]]; then
  build_note="本次复用 $REPACK_FROM 的 SDK，移除 macOS 和 Linux 运行库的本地符号。Windows 归档内容保持不变。"
fi

gh release create "$TAG" ./*.tar.gz SHA256SUMS --verify-tag --target "$COMMIT" \
  --title "Scoop CEF $TAG · Chromium $CHROMIUM" --notes-file - <<NOTES
CEF $CEF · Chromium $CHROMIUM
$build_note

三个最小 SDK 都包含延迟归还 GPU 帧的补丁，供 scoop-cef 构建和运行浏览器。根据目标平台选择一个压缩包。

- macosarm64 用于 Apple silicon Mac，包含 CEF Framework。
- linux64 用于 Linux x86-64，包含 libcef.so 和沙箱。
- windows64 用于 Windows x64，包含 libcef.dll、导入库和启动程序。

下载 SHA256SUMS 并核对所选文件的 SHA-256。若已下载全部三个包，可在同一目录执行 \`sha256sum -c SHA256SUMS\`。解包后使用 \`cef-deferred_minimal/\` 作为 SDK 根目录。
NOTES
