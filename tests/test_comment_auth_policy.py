"""Regression checks for V15.2 connection isolation and optional comment grants."""
import ast
from pathlib import Path
import unittest
from comment_auth_policy import (facebook_comment_args, valid_pending,
    select_comment_page, select_comment_channel, FB_COMMENT_SCOPES)

ROOT=Path(__file__).resolve().parents[1]
class AuthPolicyTests(unittest.TestCase):
    def test_comment_only_scope_and_configuration(self):
        args=facebook_comment_args('demo','https://example.test/callback','state')
        self.assertEqual(tuple(args['scope'].split(',')),FB_COMMENT_SCOPES)
        self.assertEqual(args['auth_type'],'rerequest')
        self.assertNotIn('config_id',args)
        config=facebook_comment_args('demo','https://example.test/callback','state','comment-only')
        self.assertEqual(config['config_id'],'comment-only')
        self.assertNotIn('scope',config)
        self.assertNotIn('auth_type',config)
    def test_callback_state_platform_and_expiry(self):
        p={'platform':'Facebook','state':'only-comment-state','created':100}
        self.assertTrue(valid_pending(p,'Facebook','only-comment-state',101))
        self.assertFalse(valid_pending(p,'YouTube','only-comment-state',101))
        self.assertFalse(valid_pending(p,'Facebook','posting-state',101))
        self.assertFalse(valid_pending(p,'Facebook','only-comment-state',701))
        self.assertFalse(valid_pending(p,'Facebook','only-comment-state',99))
        self.assertFalse(valid_pending(None,'Facebook','only-comment-state',101))
    def test_missing_meta_permission_rejected(self):
        with self.assertRaisesRegex(ValueError,'did not grant'):
            select_comment_page('page1',[{'permission':'pages_manage_engagement','status':'declined'}],[])
    def test_only_same_page_with_moderate_task(self):
        grants=[{'permission':'pages_manage_engagement','status':'granted'}]
        other={'id':'page2','access_token':'mock','tasks':['MODERATE']}
        with self.assertRaisesRegex(ValueError,'not granted'):
            select_comment_page('page1',grants,[other])
        with self.assertRaisesRegex(ValueError,'MODERATE'):
            select_comment_page('page1',grants,[dict(other,id='page1',tasks=['CREATE_CONTENT'])])
        good=dict(other,id='page1')
        self.assertEqual(select_comment_page('page1',grants,[other,good]),good)
    def test_youtube_identity_exactly_one(self):
        self.assertEqual(select_comment_channel([{'id':'id1','snippet':{'title':'Demo'}}]),('id1','Demo'))
        with self.assertRaises(ValueError): select_comment_channel([])
        with self.assertRaises(ValueError): select_comment_channel([{'id':'id1'},{'id':'id2'}])
    def test_original_connect_scopes_regression(self):
        source=(ROOT/'app.py').read_text()
        parsed=ast.parse(source)
        funcs={n.name:ast.get_source_segment(source,n) for n in parsed.body if isinstance(n,ast.FunctionDef)}
        self.assertIn("args['scope']='pages_show_list,pages_manage_posts,pages_read_engagement'",funcs['facebook_connect'])
        self.assertNotIn('pages_manage_engagement',funcs['facebook_connect'])
        self.assertIn("scopes=['https://www.googleapis.com/auth/youtube.upload']",funcs['flow'])
        self.assertNotIn('COMMENT_SCOPE',funcs['flow'])
        self.assertNotIn('comment_authorization',funcs['facebook_connect'])
        self.assertNotIn('comment_authorization',funcs['youtube_connect'])
        self.assertIn("comment_authorization.matches('Facebook')",funcs['facebook_callback'])
        self.assertIn("comment_authorization.matches('YouTube')",funcs['youtube_callback'])
    def test_comment_auth_does_not_write_original_tokens(self):
        source=(ROOT/'comment_auth.py').read_text()
        for forbidden in ('INSERT INTO thunder_facebook','UPDATE thunder_facebook','DELETE FROM thunder_facebook',
                          'INSERT INTO thunder_connections','UPDATE thunder_connections','DELETE FROM thunder_connections'):
            self.assertNotIn(forbidden,source)
        self.assertIn('INSERT INTO thunder_comment_connections',source)
        self.assertIn("os.getenv('META_COMMENT_CONFIG_ID', '')",source)
        runtime=(ROOT/'engagement_runtime.py').read_text()
        self.assertNotIn('UPDATE thunder_connections SET token',runtime)
        self.assertIn('UPDATE thunder_comment_connections SET token',runtime)

