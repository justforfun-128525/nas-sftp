import os
import socket
import sys
import paramiko
from paramiko import ServerInterface, SFTPServerInterface, SFTPServer, SFTPAttributes, SFTPHandle, SFTP_OK
from paramiko.sftp import SFTP_OP_UNSUPPORTED
import threading
from dotenv import load_dotenv

load_dotenv()

USER1 = os.getenv('USER1')
USER1_PASSWORD = os.getenv('USER1_PASSWORD')
USER2 = os.getenv('USER2')
USER2_PASSWORD = os.getenv('USER2_PASSWORD')
PORT = os.getenv('PORT')

if not USER1 or not USER1_PASSWORD or not USER2 or not USER2_PASSWORD or not PORT:
    sys.exit(1)

PORT = int(PORT)

USERS = {}
if USER1 and USER1_PASSWORD:
    USERS[USER1] = {
        'password': USER1_PASSWORD,
        'home_dir': os.getenv('USER1_HOME', f'/mnt/hdd1')
    }
if USER2 and USER2_PASSWORD:
    USERS[USER2] = {
        'password': USER2_PASSWORD,
        'home_dir': os.getenv('USER2_HOME', f'/mnt/hdd2')
    }

HOST = '0.0.0.0'


class StubServer(ServerInterface):    
    def __init__(self):
        self.authenticated_user = None
    
    def check_auth_password(self, username, password):
        if username in USERS and USERS[username]['password'] == password:
            self.authenticated_user = username
            print(f"Auth success: {username}")
            return paramiko.AUTH_SUCCESSFUL
        print(f"Auth failed: {username}")
        return paramiko.AUTH_FAILED
    
    def check_channel_request(self, kind, chanid):
        if kind == 'session':
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
    
    def get_allowed_auths(self, username):
        return 'password'


class StubSFTPHandle(SFTPHandle):
    def stat(self):
        try:
            wf = getattr(self, 'writefile', None)
            if wf is not None and hasattr(wf, 'flush'):
                wf.flush()

            rf = getattr(self, 'readfile', None)
            if rf is not None and hasattr(rf, 'flush'):
                rf.flush()

            return SFTPAttributes.from_stat(os.fstat(self.readfile.fileno()))
        except OSError as e:
            return SFTP_OP_UNSUPPORTED
    
    def chattr(self, attr):
        try:
            SFTPServer.set_file_attr(self.filename, attr)
            return SFTP_OK
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)


class StubSFTPServer(SFTPServerInterface):
    def __init__(self, server, *largs, **kwargs):
        super().__init__(server, *largs, **kwargs)
        self.user = server.authenticated_user
        self.home_dir = USERS[self.user]['home_dir']
    
    def _realpath(self, path):
        path = self.canonicalize(path)
        
        if path.startswith('/'):
            path = path[1:]
        
        real_path = os.path.join(self.home_dir, path)
        real_path = os.path.normpath(real_path)
        
        if not real_path.startswith(self.home_dir):
            real_path = self.home_dir
        
        return real_path
    
    def list_folder(self, path):
        real_path = self._realpath(path)
        try:
            out = []
            flist = os.listdir(real_path)
            for fname in flist:
                attr = SFTPAttributes.from_stat(
                    os.stat(os.path.join(real_path, fname))
                )
                attr.filename = fname
                out.append(attr)
            return out
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
    
    def stat(self, path):
        real_path = self._realpath(path)
        try:
            return SFTPAttributes.from_stat(os.stat(real_path))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
    
    def lstat(self, path):
        real_path = self._realpath(path)
        try:
            return SFTPAttributes.from_stat(os.lstat(real_path))
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)

    def statvfs(self, path):
        real_path = self._realpath(path)
        try:
            v_stat = os.statvfs(real_path)
            attr = SFTPAttributes()
            
            attr.f_bsize = v_stat.f_bsize   # 블록 크기
            attr.f_frsize = v_stat.f_frsize # 프래그먼트 크기
            attr.f_blocks = v_stat.f_blocks # 전체 블록 수
            attr.f_bfree = v_stat.f_bfree   # 여유 블록 수
            attr.f_bavail = v_stat.f_bavail # 사용 가능한 여유 블록 수
            attr.f_files = v_stat.f_files   # 전체 노드 수
            attr.f_ffree = v_stat.f_ffree   # 여유 노드 수
            attr.f_favail = v_stat.f_favail # 사용 가능한 여유 노드 수
            attr.f_flag = v_stat.f_flag     # 마운트 플래그
            attr.f_namemax = v_stat.f_namemax # 최대 파일명 길이
            
            return attr
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
    
    def open(self, path, flags, attr):
        real_path = self._realpath(path)
        try:
            # Create directory if it doesn't exist
            real_dir = os.path.dirname(real_path)
            if not os.path.exists(real_dir):
                os.makedirs(real_dir)
            
            binary_flag = getattr(os, 'O_BINARY', 0)
            flags |= binary_flag
            mode = getattr(attr, 'st_mode', None)
            if mode is not None:
                fd = os.open(real_path, flags, mode)
            else:
                fd = os.open(real_path, flags, 0o666)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        
        if (flags & os.O_CREAT) and (attr is not None):
            attr._flags &= ~attr.FLAG_PERMISSIONS
            SFTPServer.set_file_attr(real_path, attr)
        
        if flags & os.O_WRONLY:
            fstr = 'wb'
        elif flags & os.O_RDWR:
            fstr = 'rb+'
        else:
            fstr = 'rb'
        
        try:
            f = os.fdopen(fd, fstr)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        
        fobj = StubSFTPHandle(flags)
        fobj.filename = real_path
        fobj.readfile = f
        fobj.writefile = f
        return fobj
    
    def remove(self, path):
        real_path = self._realpath(path)
        try:
            os.remove(real_path)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return SFTP_OK
    
    def rename(self, oldpath, newpath):
        real_oldpath = self._realpath(oldpath)
        real_newpath = self._realpath(newpath)
        try:
            os.rename(real_oldpath, real_newpath)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return SFTP_OK
    
    def mkdir(self, path, attr):
        real_path = self._realpath(path)
        try:
            os.mkdir(real_path)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)

        if attr is not None:
            try:
                SFTPServer.set_file_attr(real_path, attr)
            except OSError:
                pass

        return SFTP_OK
    
    def rmdir(self, path):
        real_path = self._realpath(path)
        try:
            os.rmdir(real_path)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return SFTP_OK
    
    def chattr(self, path, attr):
        real_path = self._realpath(path)
        try:
            SFTPServer.set_file_attr(real_path, attr)
        except OSError as e:
            return SFTPServer.convert_errno(e.errno)
        return SFTP_OK
    
    def canonicalize(self, path):
        if path == '.':
            return '/'
        elif path.startswith('./'):
            return '/' + path[2:]
        elif not path.startswith('/'):
            return '/' + path
        else:
            return path


def generate_host_key():
    key_file = 'private.key'
    if os.path.exists(key_file):
        return paramiko.RSAKey(filename=key_file)
    else:
        print(f"No host key found. Generating new one at {key_file}...")
        key = paramiko.RSAKey.generate(2048)
        key.write_private_key_file(key_file)
        return key


def handle_client(conn, addr, host_key):
    print(f"\n[+] Connection from {addr[0]}:{addr[1]}")
    try:
        transport = paramiko.Transport(conn)
        transport.add_server_key(host_key)
        transport.set_subsystem_handler('sftp', SFTPServer, StubSFTPServer)
        
        server = StubServer()
        transport.start_server(server=server)
        
        channel = transport.accept(20)
        if channel is None:
            print(f"No channel opened by {addr}")
            return

        while transport.is_active():
            transport.join(timeout=1)
            
    except Exception as e:
        print(f"Connection error ({addr}): {e}")
    finally:
        print(f"[-] Connection closed: {addr[0]}:{addr[1]}")
        try:
            transport.close()
        except:
            pass


def start_server():
    host_key = generate_host_key()
    
    for username, config in USERS.items():
        home_dir = config['home_dir']
        if not os.path.exists(home_dir):
            print(f"Warning: Missing home dir for {username} ({home_dir})")
            print(f"  Making directory: {home_dir}")
            try:
                os.makedirs(home_dir, exist_ok=True)
            except Exception as e:
                print(f"Failed to make directory: {e}")
        else:
            print(f"Home dir OK: {username} ({home_dir})")
    
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, PORT))
    except Exception as e:
        print(f"Socket bind failed: {e}")
        sys.exit(1)
    
    print(f"\nListening on {HOST}:{PORT}...")
    print("\nAccounts:")
    for username, config in USERS.items():
        print(f"  - Username: {username}")
        print(f"    Home Dir: {config['home_dir']}")
    
    sock.listen(10)
    
    try:
        while True:
            conn, addr = sock.accept()
            client_thread = threading.Thread(
                target=handle_client, 
                args=(conn, addr, host_key)
            )
            client_thread.daemon = True
            client_thread.start()
            
    except KeyboardInterrupt:
        sock.close()
        sys.exit(0)

if __name__ == '__main__':
    start_server()