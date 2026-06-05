from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from . import __version__
from .associations import PostAssociationStore
from .config import BlogConnectionInfo, default_config_path, load_config, reset_config, save_api_token, save_config
from .markdown import process_markdown_file
from .metaweblog import MetaWeblogClient, upload_with_retry
from .post import (
    CnblogsApiError,
    CnblogsPostClient,
    build_post_payload,
    parse_category_ids,
    parse_tag_names,
    post_type_label,
)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        print_title()
        parser.print_help()
        return 0

    if args.command == "set":
        return command_set(args)
    if args.command == "set-token":
        return command_set_token(args)
    if args.command == "reset":
        return command_reset(args)

    try:
        config = load_config(Path(args.config) if args.config else None)
    except FileNotFoundError:
        print_error("您还未设置配置，请先运行：cnblogs-markdown-publisher set")
        return 1
    except Exception as exc:
        print_error(f"配置加载失败：{exc}")
        return 1

    if args.command == "post":
        return command_post(args, config)

    client = MetaWeblogClient(config)
    if args.command == "proc":
        return command_process(args, client)
    if args.command == "upload":
        return command_upload(args, client)

    parser.print_help()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cnblogs-markdown-publisher",
        description="cnblogs-markdown-publisher",
    )
    add_config_argument(parser)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command")

    set_parser = subparsers.add_parser("set", help="设置配置")
    add_config_argument(set_parser)

    token_parser = subparsers.add_parser("set-token", help="设置博客园访问令牌")
    add_config_argument(token_parser)
    token_parser.add_argument("--token", help="博客园访问令牌；不传则交互输入")

    reset_parser = subparsers.add_parser("reset", help="重置配置")
    add_config_argument(reset_parser)

    proc_parser = subparsers.add_parser("proc", help="处理 Markdown 文件")
    add_config_argument(proc_parser)
    proc_parser.add_argument("-f", "--file", required=True, help="需要处理的 Markdown 文件路径")

    upload_parser = subparsers.add_parser("upload", help="上传单个图片")
    add_config_argument(upload_parser)
    upload_parser.add_argument("-f", "--file", required=True, help="需要上传的图片路径")

    post_parser = subparsers.add_parser("post", help="上传 Markdown/html 为博客园随笔或文章")
    add_config_argument(post_parser)
    post_parser.add_argument("-f", "--file", required=True, help="需要上传的 Markdown/html 文件路径")
    post_parser.add_argument("-t", "--title", help="标题；默认使用文件名")
    post_parser.add_argument("--post-id", type=int, default=-1, help="更新已有随笔/文章的 ID；不传则新建草稿")
    post_parser.add_argument("--post-type", default="blogpost", help="发布类型：blogpost/随笔 或 article/文章")
    post_parser.add_argument("--category-ids", help="分类 ID，多个用英文逗号分隔，例如：1,2")
    post_parser.add_argument("--tags", help="标签名，多个用英文逗号分隔，例如：Python,Markdown")
    post_parser.add_argument("--token", help="临时使用的博客园访问令牌，不写入配置")
    publish_group = post_parser.add_mutually_exclusive_group()
    publish_group.add_argument("--publish", action="store_true", help="上传后直接发布")
    publish_group.add_argument("--draft", action="store_true", help="上传为草稿")

    return parser


def add_config_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        help=f"配置文件路径，默认：{default_config_path()}",
    )


def command_set(args: argparse.Namespace) -> int:
    print_msg("请输入博客ID：（如：https://www.cnblogs.com/stulzq 的博客id为 stulzq ）")
    blog_id = input().strip()
    print_msg("请输入用户名：")
    username = input().strip()
    password = getpass.getpass("请输入博客园访问令牌：")

    config = BlogConnectionInfo.from_credentials(blog_id, username, password)
    config_path = save_config(config, Path(args.config) if args.config else None)
    print_msg(f"配置设置成功！文件保存于：{config_path}")
    return 0


def command_set_token(args: argparse.Namespace) -> int:
    token = args.token or getpass.getpass("请输入博客园访问令牌：")
    token = token.strip()
    if not token:
        print_error("博客园访问令牌不能为空")
        return 1

    config_path = save_api_token(token, Path(args.config) if args.config else None)
    print_msg(f"Token 设置成功！文件保存于：{config_path}")
    return 0


def command_reset(args: argparse.Namespace) -> int:
    reset_config(Path(args.config) if args.config else None)
    print_msg("配置重置成功！")
    return 0


def command_process(args: argparse.Namespace, client: MetaWeblogClient) -> int:
    file_path = Path(args.file)
    try:
        result = process_markdown_file(
            file_path,
            lambda path: upload_with_retry(path, client),
        )
    except Exception as exc:
        print_error(str(exc))
        return 1

    print_msg(f"提取图片成功，共 {result.image_count} 个。")
    for source in result.skipped:
        print_msg(f"图片跳过：{source}")
    for source, url in result.uploaded.items():
        print_msg(f"{source} 上传成功. {url}")
    for source in result.missing:
        print_msg(f"{source} 未发现文件.")
    print_msg(f"处理完成！文件保存在：{result.output_path}")
    return 0


def command_upload(args: argparse.Namespace, client: MetaWeblogClient) -> int:
    file_path = Path(args.file)
    if not file_path.exists():
        print_error(f"文件不存在：{file_path}")
        return 1

    try:
        url = upload_with_retry(file_path, client)
    except Exception as exc:
        print_error(str(exc))
        return 1

    print_msg(f"{file_path} 上传成功. {url}")
    return 0


def command_post(args: argparse.Namespace, config: BlogConnectionInfo) -> int:
    token = (args.token or config.access_token).strip()
    if not token:
        print_error("未设置博客园访问令牌，请先运行：cnblogs-markdown-publisher set-token")
        return 1

    file_path = Path(args.file)
    publish = True if args.publish else False if args.draft else None
    try:
        target_label = post_type_label(args.post_type)
        category_ids = parse_category_ids(args.category_ids)
        tag_names = parse_tag_names(args.tags)
        client = CnblogsPostClient(token)
        base_post = client.get_post(args.post_id) if args.post_id > 0 else None
        payload = build_post_payload(
            file_path,
            title=args.title,
            post_id=args.post_id,
            category_ids=category_ids,
            tag_names=tag_names,
            publish=publish,
            base_post=base_post,
            post_type=args.post_type,
        )
        response = client.update(payload)
    except (FileNotFoundError, ValueError, CnblogsApiError) as exc:
        print_error(str(exc))
        return 1
    except Exception as exc:
        print_error(f"上传{target_label}失败：{exc}")
        return 1

    post_id = response.get("id") or payload.get("id")
    title = response.get("title") or payload.get("title")
    try:
        mapped_post_id = int(post_id)
    except (TypeError, ValueError):
        mapped_post_id = -1
    if mapped_post_id > 0:
        PostAssociationStore.load().remember(
            file_path,
            post_id=mapped_post_id,
            title=str(title or args.title or file_path.stem),
            post_type=args.post_type,
        )
    print_msg(f"{target_label}上传成功. postId: {post_id}, title: {title}")
    return 0


def print_title() -> None:
    print("cnblogs-markdown-publisher")
    print("GitHub: https://github.com/Cava1i/cnblogs-markdown-publisher")
    print("Thanks: https://github.com/stulzq/dotnet-cnblogs-tool")
    print()


def print_msg(message: str) -> None:
    print(message)


def print_error(message: str) -> None:
    print(message, file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
