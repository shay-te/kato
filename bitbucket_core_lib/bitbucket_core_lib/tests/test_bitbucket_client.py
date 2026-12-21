import unittest
from unittest.mock import call, patch

from requests import HTTPError

import requests

from bitbucket_core_lib.bitbucket_core_lib.client.bitbucket_client import (
    BITBUCKET_PAGE_LENGTH,
    BitbucketClient,
    _query_string,
)
from provider_client_base.provider_client_base.data.fields import PullRequestFields, ReviewCommentFields
from provider_client_base.provider_client_base.testing import (
    ClientTimeout,
    assert_client_headers_and_timeout,
    assert_client_basic_auth_and_timeout,
    build_review_comment,
    create_pull_request_with_defaults,
    mock_response,
)


class BitbucketClientTests(unittest.TestCase):
    def test_uses_configured_retry_count(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token', max_retries=5)
        self.assertEqual(client.max_retries, 5)

    def test_uses_minimum_retry_count_of_one(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token', max_retries=0)
        self.assertEqual(client.max_retries, 1)

    def test_uses_basic_auth_when_username_is_configured(self) -> None:
        client = BitbucketClient(
            'https://bitbucket.example',
            'bb-token',
            username='bb-user',
        )

        assert_client_basic_auth_and_timeout(self, client, 'bb-user', 'bb-token', 30)

    def test_uses_bearer_auth_when_no_username(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        assert_client_headers_and_timeout(self, client, 'bb-token', 30)

    def test_validate_connection_checks_configured_repository(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()

        with patch.object(client, '_get', return_value=response) as mock_get:
            client.validate_connection('workspace', 'repo')

        # The repository, then its pull requests — what the review scan lists.
        self.assertEqual(response.raise_for_status.call_count, 2)
        self.assertEqual(mock_get.call_args_list, [
            call('/repositories/workspace/repo'),
            call('/repositories/workspace/repo/pullrequests', params={'pagelen': 1}),
        ])

    def test_a_token_that_cannot_read_pull_requests_fails_the_check(self) -> None:
        # Reading the repository alone passed it; the review scan then got 403.
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        refused = mock_response(status_code=403, text='Your credentials lack one or more required privilege scopes.')
        refused.raise_for_status.side_effect = HTTPError('403 Client Error: Forbidden')
        with patch.object(client, '_get', side_effect=[mock_response(), refused]):
            with self.assertRaises(HTTPError):
                client.validate_connection('workspace', 'repo')

    def test_create_pull_request_normalizes_response(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={
            PullRequestFields.ID: 7,
            PullRequestFields.TITLE: 'PROJ-1: fix it already',
            'links': {'html': {'href': 'https://bitbucket/pr/7'}},
        })

        with patch.object(client, '_post', return_value=response) as mock_post:
            pr = create_pull_request_with_defaults(client, description='Ready for review')

        response.raise_for_status.assert_called_once_with()
        self.assertEqual(
            pr,
            {
                PullRequestFields.ID: '7',
                PullRequestFields.TITLE: 'PROJ-1: fix it already',
                PullRequestFields.URL: 'https://bitbucket/pr/7',
                PullRequestFields.STATE: '',
                PullRequestFields.DESTINATION_BRANCH: '',
                PullRequestFields.CREATED_AT: '',
            },
        )
        assert_client_headers_and_timeout(self, client, 'bb-token', 30)
        mock_post.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests',
            json={
                PullRequestFields.TITLE: 'PROJ-1: fix it already',
                PullRequestFields.DESCRIPTION: 'Ready for review',
                'source': {'branch': {'name': 'feature/proj-1'}},
                'destination': {'branch': {'name': 'main'}},
            },
        )

    def test_create_pull_request_limits_the_final_title_without_changing_the_description(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        prefix = 'PROJ-123 '
        for length in (254, 255, 256, 258):
            with self.subTest(length=length):
                title = prefix + 'א' * (length - len(prefix))
                response = mock_response(json_data={PullRequestFields.ID: 7})
                with patch.object(client, '_post', return_value=response) as post:
                    create_pull_request_with_defaults(client, title=title, description=title)
                payload = post.call_args.kwargs['json']
                expected = title if length <= 255 else title[:254] + '…'
                self.assertEqual(payload[PullRequestFields.TITLE], expected)
                self.assertEqual(payload[PullRequestFields.DESCRIPTION], title)

    def test_create_pull_request_retries_on_timeout(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={
            PullRequestFields.ID: 7,
            PullRequestFields.TITLE: 'PROJ-1: fix it already',
            'links': {'html': {'href': 'https://bitbucket/pr/7'}},
        })

        with patch.object(
            client,
            '_post',
            side_effect=[ClientTimeout('connection reset'), response],
        ) as mock_post:
            pr = create_pull_request_with_defaults(client)

        self.assertEqual(pr[PullRequestFields.ID], '7')
        self.assertEqual(mock_post.call_count, 2)

    def test_create_pull_request_retries_on_transient_status_code(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        retry_response = mock_response(status_code=503)
        success_response = mock_response(json_data={
            PullRequestFields.ID: 7,
            PullRequestFields.TITLE: 'PROJ-1: fix it already',
            'links': {'html': {'href': 'https://bitbucket/pr/7'}},
        })

        with patch.object(
            client,
            '_post',
            side_effect=[retry_response, success_response],
        ) as mock_post:
            pr = create_pull_request_with_defaults(client)

        self.assertEqual(pr[PullRequestFields.URL], 'https://bitbucket/pr/7')
        self.assertEqual(mock_post.call_count, 2)

    def test_create_pull_request_raises_for_invalid_payload(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={PullRequestFields.TITLE: 'missing id'})

        with patch.object(client, '_post', return_value=response):
            with self.assertRaisesRegex(ValueError, 'invalid pull request response payload'):
                create_pull_request_with_defaults(client)

    def test_create_pull_request_defaults_missing_url_to_empty(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={
            PullRequestFields.ID: 7,
            PullRequestFields.TITLE: 'PROJ-1: fix it already',
            'links': {},
        })

        with patch.object(client, '_post', return_value=response):
            pr = create_pull_request_with_defaults(client)

        self.assertEqual(pr[PullRequestFields.URL], '')

    def test_create_pull_request_defaults_missing_url_for_malformed_links(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={
            PullRequestFields.ID: 7,
            PullRequestFields.TITLE: 'PROJ-1: fix it already',
            'links': ['unexpected'],
        })

        with patch.object(client, '_post', return_value=response):
            pr = create_pull_request_with_defaults(client)

        self.assertEqual(pr[PullRequestFields.URL], '')

    def test_create_pull_request_stringifies_title_and_url(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={
            PullRequestFields.ID: 7,
            PullRequestFields.TITLE: 123,
            'links': {'html': {'href': 456}},
        })

        with patch.object(client, '_post', return_value=response):
            pr = create_pull_request_with_defaults(client)

        self.assertEqual(pr[PullRequestFields.TITLE], '123')
        self.assertEqual(pr[PullRequestFields.URL], '456')

    def test_create_pull_request_does_not_retry_non_transient_exception(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')

        with patch.object(
            client,
            '_post',
            side_effect=ValueError('invalid request'),
        ) as mock_post:
            with self.assertRaisesRegex(ValueError, 'invalid request'):
                create_pull_request_with_defaults(client)

        mock_post.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests',
            json={
                PullRequestFields.TITLE: 'PROJ-1: fix it already',
                PullRequestFields.DESCRIPTION: '',
                'source': {'branch': {'name': 'feature/proj-1'}},
                'destination': {'branch': {'name': 'main'}},
            },
        )

    def test_create_pull_request_omits_destination_when_branch_is_missing(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={
            PullRequestFields.ID: 7,
            PullRequestFields.TITLE: 'PROJ-1: fix it already',
            'links': {'html': {'href': 'https://bitbucket/pr/7'}},
        })

        with patch.object(client, '_post', return_value=response) as mock_post:
            create_pull_request_with_defaults(client, destination_branch=None)

        self.assertNotIn('destination', mock_post.call_args.kwargs['json'])

    def test_list_pull_request_comments_normalizes_response(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 99,
                        'content': {'raw': 'Please rename this variable.'},
                        'user': {'display_name': 'reviewer'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response) as mock_get:
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0].pull_request_id, '17')
        self.assertEqual(comments[0].comment_id, '99')
        self.assertEqual(comments[0].author, 'reviewer')
        self.assertEqual(comments[0].body, 'Please rename this variable.')
        self.assertEqual(
            getattr(comments[0], ReviewCommentFields.RESOLUTION_TARGET_ID),
            '99',
        )
        mock_get.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests/17/comments',
            params={'pagelen': BITBUCKET_PAGE_LENGTH, 'sort': 'created_on'},
        )

    def test_list_pull_request_comments_uses_root_comment_as_resolution_target(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 101,
                        'parent': {'id': 99},
                        'content': {'raw': 'Follow-up reply'},
                        'user': {'display_name': 'reviewer'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(
            getattr(comments[0], ReviewCommentFields.RESOLUTION_TARGET_ID),
            '99',
        )

    def test_list_pull_request_comments_skips_resolved_threads(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 99,
                        'resolution': {'type': 'resolved'},
                        'content': {'raw': 'Already handled'},
                        'user': {'display_name': 'reviewer'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(comments, [])

    def test_list_pull_request_comments_skips_deleted_items(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 99,
                        'deleted': True,
                        'content': {'raw': 'Deleted comment'},
                        'user': {'display_name': 'reviewer'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(comments, [])

    def test_list_pull_request_comments_includes_new_comment_on_resolved_thread(self) -> None:
        # A reviewer re-comments on a previously-resolved thread. The parent has
        # resolution set (it was resolved) but the new comment itself does not —
        # the bot should pick it up so it can be re-addressed.
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 101,
                        'parent': {'id': 99, 'resolution': {'type': 'resolved'}},
                        'content': {'raw': 'Still not fixed — please re-address.'},
                        'user': {'display_name': 'reviewer'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0].body, 'Still not fixed — please re-address.')

    def test_list_pull_request_comments_captures_inline_added_line(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 55,
                        'content': {'raw': 'Wrong indentation'},
                        'user': {'display_name': 'reviewer'},
                        'inline': {'path': 'src/app.py', 'to': 10, 'from': None},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '42')

        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0].file_path, 'src/app.py')
        self.assertEqual(comments[0].line_number, 10)
        self.assertEqual(comments[0].line_type, 'added')

    def test_list_pull_request_comments_captures_inline_removed_line(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 56,
                        'content': {'raw': 'Old code'},
                        'user': {'display_name': 'reviewer'},
                        'inline': {'path': 'src/app.py', 'from': 5, 'to': None},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '42')

        self.assertEqual(comments[0].line_number, 5)
        self.assertEqual(comments[0].line_type, 'removed')

    def test_list_pull_request_comments_inline_without_to_or_from(self) -> None:
        # Branch 219->222: ``inline`` is a dict but has neither ``to``
        # nor ``from`` set → file_path captured but line_number stays
        # the default empty string.
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 99,
                        'content': {'raw': 'Generic comment on file'},
                        'user': {'display_name': 'reviewer'},
                        'inline': {'path': 'src/app.py'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '42')

        self.assertEqual(len(comments), 1)
        self.assertEqual(comments[0].file_path, 'src/app.py')
        self.assertEqual(comments[0].line_number, '')
        self.assertEqual(comments[0].line_type, '')

    def test_list_pull_request_comments_captures_commit_sha(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 57,
                        'content': {'raw': 'Fix this'},
                        'user': {'display_name': 'reviewer'},
                        'commit': {'hash': 'abc123'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '42')

        self.assertEqual(comments[0].commit_sha, 'abc123')

    def test_list_pull_request_comments_uses_nickname_when_display_name_absent(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 58,
                        'content': {'raw': 'Add tests'},
                        'user': {'nickname': 'jdoe'},
                    }
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '42')

        self.assertEqual(comments[0].author, 'jdoe')

    def test_list_pull_request_comments_empty_values_returns_empty(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={'values': []})

        with patch.object(client, '_get', return_value=response):
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(comments, [])

    def test_list_pull_request_comments_follows_next_page_link(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        page1 = mock_response(json_data={
            'values': [{'id': 1, 'content': {'raw': 'page 1 comment'}, 'user': {'display_name': 'reviewer'}}],
            'next': 'https://bitbucket.example/page2',
        })
        page2 = mock_response(json_data={
            'values': [{'id': 2, 'content': {'raw': 'page 2 comment'}, 'user': {'display_name': 'reviewer'}}],
        })

        with patch.object(client, '_get', side_effect=[page1, page2]) as mock_get:
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(len(comments), 2)
        self.assertEqual(comments[0].comment_id, '1')
        self.assertEqual(comments[1].comment_id, '2')
        self.assertEqual(mock_get.call_count, 2)
        # The absolute 'next' URL is handed straight to _get_with_retry — the
        # HTTP layer's _abs_url leaves an already-absolute URL untouched (every
        # verb routes through it), so there is no doubling and no prefix-strip
        # dance. See test_list_pull_request_comments_next_page_reaches_the_
        # correct_real_url for the end-to-end (session.get) proof. No extra
        # params on page 2+.
        mock_get.assert_any_call('https://bitbucket.example/page2', params={})

    def test_list_pull_request_comments_next_page_reaches_the_correct_real_url(
        self,
    ) -> None:
        # End-to-end regression: mocks ONLY session.get (the lowest HTTP
        # layer), so this exercises the REAL url-building path for page
        # 2, not just what gets passed to `_get`. The earlier
        # "follows_next_page_link" test mocks `_get` directly and
        # therefore never catches a doubled-URL bug introduced downstream
        # of it — which is exactly how this bug shipped unnoticed.
        client = BitbucketClient('https://api.bitbucket.org/2.0', 'bb-token')
        page1 = mock_response(json_data={
            'values': [{'id': 1, 'content': {'raw': 'page 1'}, 'user': {'display_name': 'reviewer'}}],
            'next': (
                'https://api.bitbucket.org/2.0/repositories/workspace/repo/'
                'pullrequests/17/comments?pagelen=50&sort=created_on&page=2'
            ),
        })
        page2 = mock_response(json_data={
            'values': [{'id': 2, 'content': {'raw': 'page 2'}, 'user': {'display_name': 'reviewer'}}],
        })

        with patch.object(
            client.session, 'get', side_effect=[page1, page2],
        ) as mock_get:
            comments = client.list_pull_request_comments('workspace', 'repo', '17')

        self.assertEqual(len(comments), 2)
        self.assertEqual(mock_get.call_count, 2)
        # The URL actually sent for page 2 — NOT doubled.
        second_call_url = mock_get.call_args_list[1].args[0]
        self.assertEqual(
            second_call_url,
            'https://api.bitbucket.org/2.0/repositories/workspace/repo/'
            'pullrequests/17/comments?pagelen=50&sort=created_on&page=2',
        )
        self.assertNotIn('2.0/https://', second_call_url)

    def test_find_pull_requests_filters_open_pull_requests_by_branch_and_title_prefix(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 17,
                        PullRequestFields.TITLE: 'PROJ-1 fix it already',
                        'links': {'html': {'href': 'https://bitbucket/pr/17'}},
                        'source': {'branch': {'name': 'PROJ-1'}},
                    },
                    {
                        'id': 18,
                        PullRequestFields.TITLE: 'OTHER-1 Fix bug',
                        'links': {'html': {'href': 'https://bitbucket/pr/18'}},
                        'source': {'branch': {'name': 'OTHER-1'}},
                    },
                ]
            }
        )

        with patch.object(client, '_get', return_value=response) as mock_get:
            pull_requests = client.find_pull_requests(
                'workspace',
                'repo',
                source_branch='PROJ-1',
                title_prefix='PROJ-1 ',
            )

        self.assertEqual(
            pull_requests,
            [
                {
                    PullRequestFields.ID: '17',
                    PullRequestFields.TITLE: 'PROJ-1 fix it already',
                    PullRequestFields.URL: 'https://bitbucket/pr/17',
                    PullRequestFields.STATE: '',
                    PullRequestFields.DESTINATION_BRANCH: '',
                    PullRequestFields.CREATED_AT: '',
                }
            ],
        )
        mock_get.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests',
            params={'pagelen': BITBUCKET_PAGE_LENGTH},
        )

    def test_find_pull_requests_in_every_state_repeats_each_state_and_filters_the_branch(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')

        with patch.object(
            client, '_get', return_value=mock_response(json_data={'values': []}),
        ) as mock_get:
            client.find_pull_requests('workspace', 'repo', source_branch='PROJ-1', state='all')

        mock_get.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests',
            params={
                'pagelen': BITBUCKET_PAGE_LENGTH,
                'state': ['OPEN', 'MERGED', 'DECLINED', 'SUPERSEDED'],
                'q': 'source.branch.name = "PROJ-1"',
            },
        )

    def test_find_pull_requests_in_every_state_without_a_branch_sends_no_query(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')

        with patch.object(
            client, '_get', return_value=mock_response(json_data={'values': []}),
        ) as mock_get:
            client.find_pull_requests('workspace', 'repo', state='all')

        mock_get.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests',
            params={
                'pagelen': BITBUCKET_PAGE_LENGTH,
                'state': ['OPEN', 'MERGED', 'DECLINED', 'SUPERSEDED'],
            },
        )

    def test_find_pull_requests_rejects_an_unsupported_state_without_a_request(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')

        with patch.object(client, '_get') as mock_get:
            with self.assertRaisesRegex(ValueError, 'unsupported pull request state filter'):
                client.find_pull_requests('workspace', 'repo', state='MERGED')

        mock_get.assert_not_called()

    def test_find_pull_requests_normalizes_every_pull_request_state(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        cases = [
            ('OPEN', 'open'),
            ('MERGED', 'merged'),
            ('DECLINED', 'declined'),
            ('SUPERSEDED', 'declined'),
            ('SOMETHING_NEW', ''),
        ]
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': index,
                        PullRequestFields.TITLE: f'PR {index}',
                        'links': {'html': {'href': f'https://bitbucket/pr/{index}'}},
                        'source': {'branch': {'name': 'PROJ-1'}},
                        'destination': {'branch': {'name': 'main'}},
                        'state': bitbucket_state,
                        'created_on': '2026-01-01T00:00:00.000000+00:00',
                    }
                    for index, (bitbucket_state, _) in enumerate(cases, start=1)
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            prs = client.find_pull_requests(
                'workspace', 'repo', source_branch='PROJ-1', state='all',
            )

        self.assertEqual(
            [pr[PullRequestFields.STATE] for pr in prs],
            [expected for _, expected in cases],
        )
        self.assertEqual(
            {(pr[PullRequestFields.DESTINATION_BRANCH], pr[PullRequestFields.CREATED_AT]) for pr in prs},
            {('main', '2026-01-01T00:00:00.000000+00:00')},
        )

    def test_query_string_escapes_quotes_and_backslashes(self) -> None:
        self.assertEqual(_query_string('feature/x'), '"feature/x"')
        self.assertEqual(_query_string('a"b\\c'), '"a\\"b\\\\c"')

    def test_find_pull_requests_returns_all_when_no_filters(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 1,
                        PullRequestFields.TITLE: 'A',
                        'links': {'html': {'href': 'https://x/1'}},
                        'source': {'branch': {'name': 'branch-a'}},
                    },
                    {
                        'id': 2,
                        PullRequestFields.TITLE: 'B',
                        'links': {'html': {'href': 'https://x/2'}},
                        'source': {'branch': {'name': 'branch-b'}},
                    },
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            prs = client.find_pull_requests('workspace', 'repo')

        self.assertEqual(len(prs), 2)

    def test_find_pull_requests_skips_non_dict_items(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={'values': ['not-a-dict', None]})

        with patch.object(client, '_get', return_value=response):
            prs = client.find_pull_requests('workspace', 'repo')

        self.assertEqual(prs, [])

    def test_find_pull_requests_filter_by_source_branch_only(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            json_data={
                'values': [
                    {
                        'id': 1,
                        PullRequestFields.TITLE: 'Any title',
                        'links': {'html': {'href': ''}},
                        'source': {'branch': {'name': 'feat-1'}},
                    },
                    {
                        'id': 2,
                        PullRequestFields.TITLE: 'Other title',
                        'links': {'html': {'href': ''}},
                        'source': {'branch': {'name': 'feat-2'}},
                    },
                ]
            }
        )

        with patch.object(client, '_get', return_value=response):
            prs = client.find_pull_requests('workspace', 'repo', source_branch='feat-1')

        self.assertEqual(len(prs), 1)
        self.assertEqual(prs[0][PullRequestFields.ID], '1')

    def test_decline_pull_request_posts_to_decline_endpoint(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(json_data={PullRequestFields.ID: 31, 'state': 'DECLINED'})

        with patch.object(client, '_post', return_value=response) as mock_post:
            result = client.decline_pull_request('workspace', 'repo', ' 31 ')

        self.assertIsNone(result)
        response.raise_for_status.assert_called_once_with()
        mock_post.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests/31/decline',
        )

    def test_decline_pull_request_retries_on_transient_status_code(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        retry_response = mock_response(status_code=503)
        success_response = mock_response()

        with patch.object(
            client,
            '_post',
            side_effect=[retry_response, success_response],
        ) as mock_post, patch(
            'provider_client_base.provider_client_base.helpers.retry_utils.time.sleep',
        ):
            client.decline_pull_request('workspace', 'repo', '31')

        self.assertEqual(mock_post.call_count, 2)
        success_response.raise_for_status.assert_called_once_with()

    def test_decline_pull_request_raises_with_detail_when_bitbucket_refuses(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response(
            status_code=400,
            json_data={
                'type': 'error',
                'error': {'message': 'You can only decline open pull requests.'},
            },
        )
        response.raise_for_status.side_effect = requests.HTTPError('400 Client Error')

        with patch.object(client, '_post', return_value=response):
            with self.assertRaisesRegex(
                requests.HTTPError,
                '400 Client Error: You can only decline open pull requests.',
            ):
                client.decline_pull_request('workspace', 'repo', '31')

    def test_decline_pull_request_raises_for_blank_id_without_a_request(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')

        for blank_id in ('', '   '):
            with self.subTest(pull_request_id=blank_id):
                with patch.object(client, '_post') as mock_post:
                    with self.assertRaisesRegex(
                        ValueError, 'bitbucket pull request id is required',
                    ):
                        client.decline_pull_request('workspace', 'repo', blank_id)
                mock_post.assert_not_called()

    def test_resolve_review_comment_posts_to_resolution_endpoint(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()
        comment = build_review_comment(
            resolution_target_id='99',
            resolution_target_type='comment',
            resolvable=True,
        )

        with patch.object(client, '_post', return_value=response) as mock_post:
            client.resolve_review_comment('workspace', 'repo', comment)

        response.raise_for_status.assert_called_once_with()
        mock_post.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests/17/comments/99/resolve',
        )

    def test_resolve_review_comment_falls_back_to_comment_id(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()
        # No RESOLUTION_TARGET_ID set, so it falls back to comment_id
        comment = build_review_comment(comment_id='42')

        with patch.object(client, '_post', return_value=response) as mock_post:
            client.resolve_review_comment('workspace', 'repo', comment)

        mock_post.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests/17/comments/42/resolve',
        )

    def test_resolve_review_comment_raises_when_no_id_available(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        comment = build_review_comment(comment_id='', pull_request_id='17')

        with self.assertRaisesRegex(ValueError, 'bitbucket review comment id is required'):
            client.resolve_review_comment('workspace', 'repo', comment)

    def test_reply_to_review_comment_posts_thread_reply(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()
        response.ok = True
        comment = build_review_comment(
            resolution_target_id='99',
            resolution_target_type='comment',
            resolvable=True,
        )

        with patch.object(client, '_post', return_value=response) as mock_post:
            client.reply_to_review_comment(
                'workspace',
                'repo',
                comment,
                'Done. Added support for creating new options.',
            )

        mock_post.assert_called_once_with(
            '/repositories/workspace/repo/pullrequests/17/comments',
            json={
                'content': {'raw': 'Done. Added support for creating new options.'},
                'parent': {'id': 99},
            },
        )

    def test_reply_to_review_comment_raises_when_no_id(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()
        response.ok = True
        comment = build_review_comment(comment_id='', pull_request_id='17')

        with self.assertRaisesRegex(ValueError, 'bitbucket review comment id is required'):
            client.reply_to_review_comment('workspace', 'repo', comment, 'reply')

    def test_reply_to_review_comment_raises_on_non_integer_id(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()
        response.ok = True
        comment = build_review_comment(resolution_target_id='not-a-number')

        with self.assertRaisesRegex(ValueError, 'invalid bitbucket review comment id'):
            client.reply_to_review_comment('workspace', 'repo', comment, 'reply')

    def test_reply_to_review_comment_raises_with_response_body_on_non_ok(self) -> None:
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()
        response.ok = False
        response.status_code = 400
        response.text = '{"type":"error","error":{"message":"parent comment is a reply"}}'
        comment = build_review_comment(
            resolution_target_id='99',
            resolution_target_type='comment',
            resolvable=True,
        )

        with patch.object(client, '_post', return_value=response):
            with self.assertRaisesRegex(RuntimeError,
                                        'bitbucket rejected reply.*HTTP 400'):
                client.reply_to_review_comment(
                    'workspace', 'repo', comment, 'fixed it',
                )


class BitbucketClientDefensiveBranchTests(unittest.TestCase):
    def test_find_pull_requests_skips_when_title_prefix_mismatch(self) -> None:
        # Line 108: title doesn't start with prefix → skip.
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        pr_keep = {
            'id': 1, 'title': 'PROJ-1: keep',
            'source': {'branch': {'name': 'feat/1'}},
            'destination': {'branch': {'name': 'main'}},
            'description': '', 'links': {}, 'state': 'OPEN',
        }
        pr_drop = {
            'id': 2, 'title': 'other: drop',
            'source': {'branch': {'name': 'feat/2'}},
            'destination': {'branch': {'name': 'main'}},
            'description': '', 'links': {}, 'state': 'OPEN',
        }
        get_response = mock_response(json_data={'values': [pr_keep, pr_drop]})
        with patch.object(client, '_get_with_retry', return_value=get_response):
            results = client.find_pull_requests(
                'workspace', 'repo', title_prefix='PROJ-1:',
            )
        self.assertEqual(len(results), 1)

    def test_reply_swallows_exception_reading_response_text(self) -> None:
        # Lines 160-161: ``response.text`` raises → swallow, build error
        # message with empty detail.
        client = BitbucketClient('https://bitbucket.example', 'bb-token')
        response = mock_response()
        response.ok = False
        response.status_code = 500
        # Force ``response.text`` accessor to raise.
        type(response).text = property(
            lambda self: (_ for _ in ()).throw(RuntimeError('cannot decode')),
        )
        comment = build_review_comment(
            resolution_target_id='99',
            resolution_target_type='comment',
            resolvable=True,
        )
        with patch.object(client, '_post', return_value=response):
            with self.assertRaisesRegex(RuntimeError, 'HTTP 500'):
                client.reply_to_review_comment('workspace', 'repo', comment, 'fix')
