"""Run on your own trusted computer only if old V14 APP_SECRET_KEY was absent."""
import getpass,hashlib
if __name__=='__main__':
 print('Use only if APP_SECRET_KEY was NOT configured on the old service.')
 print('The output is a secret. Never share it or paste it into chat/GitHub.')
 password=getpass.getpass('Old ADMIN_PASSWORD: ')
 client_secret=getpass.getpass('Old YOUTUBE_CLIENT_SECRET: ')
 print('Set this exact value as APP_SECRET_KEY in the new service:')
 print(hashlib.sha256((password+client_secret).encode()).hexdigest())
