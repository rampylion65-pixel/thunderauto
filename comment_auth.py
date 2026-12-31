"""Optional authorization using original callback URIs but distinct state and token storage.
Normal Facebook/YouTube publishing connects never use this module's credentials.
"""
import os, time, secrets
from urllib.parse import urlencode
from flask import request, session, flash, abort, redirect
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from comment_auth_policy import (facebook_comment_args, valid_pending,
                                select_comment_page, select_comment_channel, YT_COMMENT_SCOPE)

class CommentAuthorization:
    def __init__(self, app, db, profile_id, back, cipher, graph_get, safe_error):
        self.app, self.db, self.profile_id, self.back = app, db, profile_id, back
        self.cipher, self.graph, self.safe_error = cipher, graph_get, safe_error
        app.add_url_rule('/engagement/authorize', 'comment_authorize', self.start, methods=['POST'])
        app.add_url_rule('/engagement/disconnect', 'comment_disconnect', self.disconnect, methods=['POST'])

    def flow(self, state=None):
        return Flow.from_client_config({'web': {
            'client_id': os.environ['YOUTUBE_CLIENT_ID'],
            'client_secret': os.environ['YOUTUBE_CLIENT_SECRET'],
            'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
            'token_uri': 'https://oauth2.googleapis.com/token'}},
            scopes=[YT_COMMENT_SCOPE], state=state, redirect_uri=os.environ['YOUTUBE_REDIRECT_URI'],
            autogenerate_code_verifier=True)

    def start(self):
        profile = self.profile_id()
        platform = request.form.get('platform')
        if platform not in ('Facebook','YouTube'):
            abort(400, 'Choose the platform for optional comment access.')
        with self.db() as c:
            if platform == 'Facebook':
                posting = c.execute('SELECT page_id FROM thunder_facebook WHERE profile_id=%s', (profile,)).fetchone()
            else:
                posting = c.execute('SELECT profile_id FROM thunder_connections WHERE profile_id=%s', (profile,)).fetchone()
        if not posting:
            abort(400, 'Connect the original publishing account first.')
        try:
            if platform == 'Facebook':
                state = secrets.token_urlsafe(32)
                args = facebook_comment_args(os.environ['META_APP_ID'], os.environ['META_REDIRECT_URI'],
                    state, os.getenv('META_COMMENT_CONFIG_ID', ''))
                url = 'https://www.facebook.com/'+os.getenv('META_GRAPH_VERSION','v24.0')+'/dialog/oauth?'+urlencode(args)
                pending = {'page': posting['page_id']}
            else:
                f = self.flow()
                url, state = f.authorization_url(access_type='offline', prompt='consent')
                pending = {'verifier': f.code_verifier}
        except Exception as e:
            self.app.logger.warning('Unable to start optional comment authorization: %s', type(e).__name__)
            flash('Could not start comment authorization. Verify the existing provider settings.')
            return self.back(profile, 'comments')
        session['comment_auth'] = {**pending, 'platform': platform, 'profile': profile,
                                   'state': state, 'created': time.time()}
        return redirect(url)

    def matches(self, platform):
        # Only the exact state from the separate comment start may enter this callback.
        p = session.get('comment_auth')
        state = request.args.get('state', '')
        expected = p.get('state') if isinstance(p, dict) and p.get('platform') == platform else None
        return isinstance(expected, str) and bool(state) and secrets.compare_digest(expected, state)

    def callback(self, platform):
        p = session.pop('comment_auth', None)
        if not valid_pending(p, platform, request.args.get('state', ''), time.time()):
            abort(400, 'Expired or invalid comment authorization. Start from Auto Comments.')
        profile = p['profile']
        if request.args.get('error') or not request.args.get('code'):
            flash('Comment access was not granted; original publishing connection is unchanged.')
            return self.back(profile, 'comments')
        try:
            if platform == 'Facebook':
                identity, label, raw_token = self.facebook_grant(p, request.args['code'])
            else:
                identity, label, raw_token = self.youtube_grant(p, request.args['code'])
            with self.db() as c:
                # Recheck that publishing account still exists and (FB) is the same Page.
                if platform == 'Facebook':
                    current = c.execute('SELECT page_id FROM thunder_facebook WHERE profile_id=%s FOR UPDATE',
                                        (profile,)).fetchone()
                    if not current or str(current['page_id']) != str(identity):
                        raise ValueError('The publishing Page changed during authorization. Start again.')
                else:
                    current = c.execute('SELECT profile_id FROM thunder_connections WHERE profile_id=%s FOR UPDATE',
                                        (profile,)).fetchone()
                    if not current:
                        raise ValueError('The publishing channel was disconnected. Connect it first.')
                c.execute("""INSERT INTO thunder_comment_connections(profile_id,platform,identity_id,identity_name,token)
                  VALUES(%s,%s,%s,%s,%s) ON CONFLICT(profile_id,platform) DO UPDATE SET
                  identity_id=EXCLUDED.identity_id,identity_name=EXCLUDED.identity_name,token=EXCLUDED.token,authorized_at=now()""",
                  (profile, platform, identity, str(label)[:250], self.cipher().encrypt(raw_token.encode()).decode()))
            flash(f'{platform} comment access connected: {label}. Original publishing credentials unchanged.')
        except ValueError as e:
            # Only display our fixed policy messages; never echo provider credentials.
            if type(e) is ValueError and str(e).startswith(('Meta did not grant','The currently connected Page','The connected Facebook account','Choose exactly one','The publishing','Google did not grant','Google did not return','Facebook Page identity')):
                message = str(e)
            else:
                message = 'Provider returned an invalid authorization response.'
            flash(message+' Publishing connection unchanged.')
        except Exception as e:
            self.app.logger.warning('Optional %s comment authorization failed: %s', platform, type(e).__name__)
            flash('Comment authorization failed: '+self.safe_error(e)[0]+'. Publishing connection unchanged.')
        return self.back(profile, 'comments')

    def facebook_grant(self, pending, code):
        token = self.graph('oauth/access_token', params={
            'client_id':os.environ['META_APP_ID'], 'client_secret':os.environ['META_APP_SECRET'],
            'redirect_uri':os.environ['META_REDIRECT_URI'], 'code':code})['access_token']
        token = self.graph('oauth/access_token', params={
            'grant_type':'fb_exchange_token', 'client_id':os.environ['META_APP_ID'],
            'client_secret':os.environ['META_APP_SECRET'], 'fb_exchange_token':token})['access_token']
        permissions = self.graph('me/permissions', token=token)['data']
        pages = self.graph('me/accounts', token=token, params={'fields':'id,name,access_token,tasks','limit':100})['data']
        page = select_comment_page(pending['page'], permissions, pages)
        access = page['access_token']
        actual = self.graph('me', token=access, params={'fields':'id'})
        if str(actual.get('id')) != str(page['id']):
            raise ValueError('Facebook Page identity mismatch.')
        return str(page['id']), page.get('name') or page['id'], access

    def youtube_grant(self, pending, code):
        flow = self.flow(pending['state'])
        flow.code_verifier = pending.get('verifier')
        flow.fetch_token(code=code)
        creds = flow.credentials
        if not creds.has_scopes([YT_COMMENT_SCOPE]):
            raise ValueError('Google did not grant the required comment access.')
        if not creds.refresh_token:
            raise ValueError('Google did not return offline access. Authorize comments again.')
        api = build('youtube','v3',credentials=creds,cache_discovery=False)
        identity, name = select_comment_channel(api.channels().list(part='id,snippet',mine=True).execute().get('items',[]))
        return identity, name, creds.to_json()

    def disconnect(self):
        profile = self.profile_id()
        platform = request.form.get('platform')
        if platform not in ('Facebook','YouTube'):
            abort(400)
        with self.db() as c:
            c.execute('DELETE FROM thunder_comment_connections WHERE profile_id=%s AND platform=%s', (profile,platform))
        flash('Local comment access removed. Publishing connection unchanged; already-submitted comments remain.')
        return self.back(profile,'comments')
