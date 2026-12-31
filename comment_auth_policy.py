"""Pure policy helpers for optional, isolated comment authorization."""
import secrets

FB_COMMENT_SCOPES = ('pages_show_list', 'pages_manage_posts', 'pages_read_engagement', 'pages_manage_engagement')
YT_COMMENT_SCOPE = 'https://www.googleapis.com/auth/youtube.force-ssl'
MAX_AUTH_AGE = 600

def facebook_comment_args(app_id, redirect_uri, state, config_id=''):
    args = {'client_id': app_id, 'redirect_uri': redirect_uri, 'state': state, 'response_type': 'code'}
    if config_id:
        args['config_id'] = config_id
    else:
        args['scope'] = ','.join(FB_COMMENT_SCOPES)
        args['auth_type'] = 'rerequest'
    return args

def valid_pending(pending, platform, state, now):
    if not isinstance(pending, dict) or pending.get('platform') != platform:
        return False
    expected = pending.get('state')
    started = pending.get('created')
    return (isinstance(expected, str) and isinstance(state, str) and
            isinstance(started, (int, float)) and 0 <= now-started <= MAX_AUTH_AGE
            and secrets.compare_digest(expected, state))

def select_comment_page(expected_page, permission_rows, pages):
    granted = {p.get('permission') for p in permission_rows if p.get('status') == 'granted'}
    if 'pages_manage_engagement' not in granted:
        raise ValueError('Meta did not grant pages_manage_engagement. Check app permission access and authorize comments again.')
    page = next((p for p in pages if str(p.get('id')) == str(expected_page)), None)
    if not page or not page.get('access_token'):
        raise ValueError('The currently connected Page was not granted to this app. Select that Page in Facebook.')
    if 'MODERATE' not in (page.get('tasks') or []):
        raise ValueError('The connected Facebook account does not have the Page MODERATE task.')
    return page

def select_comment_channel(channels):
    eligible = [p for p in channels if p.get('id')]
    if len(eligible) != 1:
        raise ValueError('Choose exactly one YouTube channel in Google authorization.')
    channel = eligible[0]
    return channel['id'], channel.get('snippet', {}).get('title') or channel['id']
