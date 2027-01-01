# The pzserver package is not in site-packages: pz-dev also mounts this folder into containers with another Python.
%global pylib %{_datadir}/pz-server

Name:           pz-server
Version:        0.2.3
Release:        1%{?dist}
Summary:        Manage Project Zomboid dedicated servers

License:        MIT
URL:            https://github.com/swinzy/pzserver-cli
Source0:        %{url}/archive/v%{version}/pzserver-cli-%{version}.tar.gz

BuildArch:      noarch
BuildRequires:  python3-devel >= 3.11
# For the tests
BuildRequires:  procps-ng

Requires:       python3 >= 3.11
# Only for servers on other machines
Recommends:     openssh-clients

%description
Manages Project Zomboid (Build 42) dedicated servers from the command line:
start and stop, settings, sandbox options, mods, logs, exports and backups, on
the same machine or over SSH. It works for servers that it starts itself, that
run as a systemd unit, or that run in a Podman or Docker container.

It does not include or download the game. It is not affiliated with or endorsed
by The Indie Stone.

%prep
%autosetup -n pzserver-cli-%{version}
# The logo is not MIT, and .gitattributes keeps it out of the source.
test ! -e logo.png
sed -i -e '/^<p align="center">$/,/^$/d' -e 's/, except for the logo: see .*/./' README.md
! grep -i logo README.md

%build
sed 's|@DATADIR@|%{_datadir}|' packaging/pz-server.in > pz-server
grep -qx '__version__ = "%{version}"' pzserver/__init__.py

%install
install -Dpm 755 pz-server %{buildroot}%{_bindir}/pz-server
install -d %{buildroot}%{pylib}/pzserver
install -pm 644 pzserver/*.py %{buildroot}%{pylib}/pzserver/
# "hosts install" puts it into the copies that it makes.
ln -s ../licenses/pz-server/LICENSE %{buildroot}%{pylib}/LICENSE
%py_byte_compile %{python3} %{buildroot}%{pylib}

%check
cd tests
PYTHONPATH=%{buildroot}%{pylib} %{python3} -m unittest

%files
%license LICENSE
%doc README.md docs/install.md docs/library.md docs/ssh.md
%{_bindir}/pz-server
%{pylib}/

%changelog
* Fri Jan 01 2027 Stephen Zhang <git-noreply@swz.dev> - 0.2.3-1
- Add files put and files remove for what mods keep in mod_storage
- Say when files get has hidden something in the copy
- Fix endless work on text files with very long lines

* Thu Dec 31 2026 Stephen Zhang <git-noreply@swz.dev> - 0.2.2-1
- Add a default server: servers default, and the variable PZ_SERVER
- Show the last restart when empty in one line; add status --full

* Thu Dec 31 2026 Stephen Zhang <git-noreply@swz.dev> - 0.2.1-1
- Add restart --when-empty and stop --when-empty, and --backup for both

* Thu Dec 31 2026 Stephen Zhang <git-noreply@swz.dev> - 0.2.0-1
- First package
