from __future__ import annotations

from typing import Any

from bitbucket_core_lib.bitbucket_core_lib.client.auth import bitbucket_basic_auth_header
from provider_client_base.provider_client_base.pull_request_client_base import PullRequestClientBase
from provider_client_base.provider_client_base.data.fields import (
    PullRequestFields,
    PullRequestStates,
    ReviewCommentFields,
)
from provider_client_base.provider_client_base.data.review_comment import ReviewComment
from utils_core_lib.utils_core_lib.text_utils import (
    dict_from_mapping,
    list_from_mapping,
    normalized_text,
    text_from_attr,
    text_from_mapping,
)

# Bitbucket rejected pagelen values around 100 in live API checks ("Invalid pagelen"),
# so keep PR and PR-comment pagination at a smaller safe value.
BITBUCKET_PAGE_LENGTH = 50
BITBUCKET_PR_TITLE_LIMIT = 255

# A pull request's ``state`` as Bitbucket names it. SUPERSEDED (replaced by
# another pull request) was closed without merging, like DECLINED.
_PULL_REQUEST_STATES = {
    'open': PullRequestStates.OPEN,
    'merged': PullRequestStates.MERGED,
    'declined': PullRequestStates.DECLINED,
    'superseded': PullRequestStates.DECLINED,
}
# Bitbucket lists only OPEN pull requests unless ``state`` is given; it takes
# one ``state`` per value, repeated, to ask for several.
_ALL_STATE_PARAMS = ['OPEN', 'MERGED', 'DECLINED', 'SUPERSEDED']


class BitbucketClient(PullRequestClientBase):
    provider_name = 'bitbucket'

    def __init__(
        self,
        base_url: str,
        token: str,
        max_retries: int = 3,
        *,
        username: str = '',
    ) -> None:
        super().__init__(base_url, token, timeout=30, max_retries=max_retries)
        auth_username = normalized_text(username)
        if auth_username:
            self.set_headers({'Authorization': bitbucket_basic_auth_header(auth_username, token)})

    def validate_connection(self, repo_owner: str, repo_slug: str) -> None:
        """The repository, then its pull requests: reading the repository
        alone passed a token with no pull request scope, which the first
        lookup of a pull request then got 403 for."""
        response = self._get_with_retry(f'/repositories/{repo_owner}/{repo_slug}')
        self.raise_for_status_with_detail(response)
        response = self._get_with_retry(
            f'/repositories/{repo_owner}/{repo_slug}/pullrequests', params={'pagelen': 1},
        )
        self.raise_for_status_with_detail(response)

    def create_pull_request(
        self,
        title: str,
        source_branch: str,
        repo_owner: str,
        repo_slug: str,
        destination_branch: str | None = None,
        description: str = '',
    ) -> dict[str, str]:
        response = self._post_with_retry(
            f'/repositories/{repo_owner}/{repo_slug}/pullrequests',
            json=self._pull_request_payload(
                title=title,
                source_branch=source_branch,
                destination_branch=destination_branch,
                description=description,
            ),
        )
        # Detail-preserving: Bitbucket rejects a pull request with a 400 whose
        # BODY carries the only useful part ("there are no changes to be
        # pulled" when the branch is already merged, or a duplicate-PR
        # message). Plain ``raise_for_status`` dropped it and the operator saw
        # a bare status code against a task that had actually shipped.
        self.raise_for_status_with_detail(response)
        return self._normalize_pr(response.json())

    def list_pull_request_comments(
        self,
        repo_owner: str,
        repo_slug: str,
        pull_request_id: str,
    ) -> list[ReviewComment]:
        url = f'/repositories/{repo_owner}/{repo_slug}/pullrequests/{pull_request_id}/comments'
        params: dict = {'pagelen': BITBUCKET_PAGE_LENGTH, 'sort': 'created_on'}
        all_comments: list[ReviewComment] = []
        while url:
            response = self._get_with_retry(url, params=params)
            response.raise_for_status()
            payload = response.json() or {}
            all_comments.extend(self._normalize_comments(payload, pull_request_id))
            # Bitbucket's ``next`` is a FULLY QUALIFIED URL. Pass it straight
            # through: every verb builds its URL via ``RetryingClientBase._abs_url``,
            # which leaves an already-absolute URL untouched, so this fetches the
            # real next page instead of the doubled, 404-ing ``base_url + next``
            # that used to silently drop every comment past page 1. No
            # prefix-stripping dance needed now that the guard lives in the one
            # place every verb goes through.
            url = str(payload.get('next') or '')
            params = {}
        return all_comments

    def find_pull_requests(
        self,
        repo_owner: str,
        repo_slug: str,
        *,
        source_branch: str = '',
        title_prefix: str = '',
        state: str = PullRequestStates.OPEN,
    ) -> list[dict[str, str]]:
        normalized_source_branch = normalized_text(source_branch)
        response = self._get_with_retry(
            f'/repositories/{repo_owner}/{repo_slug}/pullrequests',
            params=self._find_pull_requests_params(
                self._lookup_state(state), normalized_source_branch,
            ),
        )
        response.raise_for_status()
        payload = response.json() or {}
        values = list_from_mapping(payload, 'values')
        normalized_title_prefix = normalized_text(title_prefix)
        matches: list[dict[str, str]] = []
        for item in values:
            if not isinstance(item, dict):
                continue
            source = dict_from_mapping(item, 'source')
            branch = dict_from_mapping(source, 'branch')
            item_source_branch = normalized_text(branch.get('name', ''))
            if normalized_source_branch and item_source_branch != normalized_source_branch:
                continue
            item_title = normalized_text(item.get(PullRequestFields.TITLE, ''))
            if normalized_title_prefix and not item_title.startswith(normalized_title_prefix):
                continue
            matches.append(self._normalize_pr(item))
        return matches

    def decline_pull_request(
        self,
        repo_owner: str,
        repo_slug: str,
        pull_request_id: str,
    ) -> None:
        normalized_pull_request_id = normalized_text(pull_request_id)
        if not normalized_pull_request_id:
            raise ValueError('bitbucket pull request id is required to decline the pull request')
        response = self._post_with_retry(
            f'/repositories/{repo_owner}/{repo_slug}/pullrequests/{normalized_pull_request_id}/decline',
        )
        # Detail-preserving: a refusal (already merged / declined) is a 400
        # whose body is the only place Bitbucket says which.
        self.raise_for_status_with_detail(response)

    def resolve_review_comment(
        self,
        repo_owner: str,
        repo_slug: str,
        comment: ReviewComment,
    ) -> None:
        resolution_target_id = text_from_attr(
            comment,
            ReviewCommentFields.RESOLUTION_TARGET_ID,
        ) or normalized_text(comment.comment_id)
        if not resolution_target_id:
            raise ValueError('bitbucket review comment id is required to resolve the thread')
        response = self._post_with_retry(
            f'/repositories/{repo_owner}/{repo_slug}/pullrequests/{comment.pull_request_id}/comments/{resolution_target_id}/resolve',
        )
        response.raise_for_status()

    def reply_to_review_comment(
        self,
        repo_owner: str,
        repo_slug: str,
        comment: ReviewComment,
        body: str,
    ) -> None:
        parent_id_text = text_from_attr(
            comment,
            ReviewCommentFields.RESOLUTION_TARGET_ID,
        ) or normalized_text(comment.comment_id)
        if not parent_id_text:
            raise ValueError('bitbucket review comment id is required to post a reply')
        try:
            parent_id = int(parent_id_text)
        except ValueError as exc:
            raise ValueError(
                f'invalid bitbucket review comment id for reply: {parent_id_text}'
            ) from exc
        request_body = {
            'content': {'raw': normalized_text(body)},
            'parent': {'id': parent_id},
        }
        response = self._post_with_retry(
            f'/repositories/{repo_owner}/{repo_slug}/pullrequests/{comment.pull_request_id}/comments',
            json=request_body,
        )
        if not response.ok:
            detail = ''
            try:
                detail = response.text[:1000]
            except Exception:
                pass
            raise RuntimeError(
                f'bitbucket rejected reply to PR {comment.pull_request_id} '
                f'comment {parent_id}: HTTP {response.status_code} — {detail}'
            )

    @staticmethod
    def _pull_request_payload(
        title: str,
        source_branch: str,
        destination_branch: str | None,
        description: str,
    ) -> dict[str, Any]:
        if len(title) > BITBUCKET_PR_TITLE_LIMIT:
            title = title[:BITBUCKET_PR_TITLE_LIMIT - 1].rstrip() + '…'
        payload = {
            PullRequestFields.TITLE: title,
            PullRequestFields.DESCRIPTION: description,
            'source': {'branch': {'name': source_branch}},
        }
        if destination_branch:
            payload['destination'] = {'branch': {'name': destination_branch}}
        return payload

    @staticmethod
    def _find_pull_requests_params(lookup_state: str, source_branch: str) -> dict[str, Any]:
        params: dict[str, Any] = {'pagelen': BITBUCKET_PAGE_LENGTH}
        if lookup_state != PullRequestStates.ALL:
            return params
        params['state'] = list(_ALL_STATE_PARAMS)
        if source_branch:
            # Every pull request the repository ever had runs to many pages;
            # the branch's own are a handful. Filtered on the server, the
            # branch's merged pull request is on page one, not lost past it.
            params['q'] = f'source.branch.name = {_query_string(source_branch)}'
        return params

    @classmethod
    def _normalize_pr(cls, payload: dict[str, Any]) -> dict[str, str]:
        links = dict_from_mapping(payload, 'links')
        html_link = dict_from_mapping(links, 'html')
        destination = dict_from_mapping(payload, 'destination')
        return cls._normalized_pull_request(
            payload,
            id_key=PullRequestFields.ID,
            url=html_link.get('href', ''),
            state=cls._mapped_state(text_from_mapping(payload, 'state'), _PULL_REQUEST_STATES),
            destination_branch=text_from_mapping(dict_from_mapping(destination, 'branch'), 'name'),
            created_at=text_from_mapping(payload, 'created_on'),
        )

    @classmethod
    def _normalize_comments(cls, payload: dict[str, Any], pull_request_id: str) -> list[ReviewComment]:
        values = list_from_mapping(payload, 'values')
        comments: list[ReviewComment] = []
        for item in values:
            if not isinstance(item, dict) or item.get('deleted'):
                continue
            parent = dict_from_mapping(item, 'parent')
            if item.get('resolution'):
                continue
            content = dict_from_mapping(item, 'content')
            author = dict_from_mapping(item, 'user')
            display_name = author.get('display_name', '')
            nickname = author.get('nickname', '')
            # Stable handles, in the order a host is configured by. Bitbucket
            # renders ``display_name`` ("Shay Tessler") but is CONFIGURED by
            # username/nickname, so the identity check needs these too.
            account_id = normalized_text(
                author.get('account_id', '') or author.get('uuid', '')
            )
            resolution_target_id = normalized_text(
                parent.get('id', '') or item.get('id', '')
            )
            inline = dict_from_mapping(item, 'inline')
            file_path = ''
            line_number: object = ''
            line_type = ''
            if inline:
                file_path = inline.get('path', '') or ''
                if inline.get('to') is not None:
                    line_number = inline.get('to')
                    line_type = 'added'
                elif inline.get('from') is not None:
                    line_number = inline.get('from')
                    line_type = 'removed'
            commit = dict_from_mapping(item, 'commit')
            commit_sha = commit.get('hash', '') if commit else ''
            comment = cls._review_comment_from_values(
                pull_request_id=pull_request_id,
                comment_id=item.get('id', ''),
                author=display_name or nickname or '',
                author_id=nickname or account_id or '',
                body=content.get('raw', ''),
                resolution_target_id=resolution_target_id,
                resolution_target_type='comment',
                file_path=file_path,
                line_number=line_number,
                line_type=line_type,
                commit_sha=commit_sha,
            )
            comments.append(comment)
        return [comment for comment in comments if comment.comment_id]


def _query_string(value: str) -> str:
    """``value`` as a double-quoted string literal of Bitbucket's ``q`` language."""
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'
