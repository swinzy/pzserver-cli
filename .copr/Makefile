# COPR's "make srpm" method. The source is the release on GitHub that the spec file names.
srpm:
	dnf -y install rpm-build rpmdevtools
	spectool -g -C "$(outdir)" "$(spec)"
	rpmbuild -bs --define "_sourcedir $(outdir)" --define "_srcrpmdir $(outdir)" "$(spec)"
