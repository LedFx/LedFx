# QLC+ 5: https://www.qlcplus.org/download
# Its package is built for Ubuntu 24.04's Qt.
FROM ubuntu:24.04@sha256:541f4bc68ba6724c7bbf055e3f8e9fd1be134f690a5521a22e7904249ed82f09
ADD --checksum=sha256:945d1c3c5bc62de193a5e2309f8aa97f9a835fbf15f3acd63548c79a11d91978 \
	https://www.qlcplus.org/downloads/5.3.1/qlcplus5_5.3.1_amd64.deb /tmp/
ADD --checksum=sha256:304f0b483f6c8f9aba24275ea32e89d92d72b384b161298fb04d995623fcd99d \
	https://www.qlcplus.org/downloads/5.3.1/qlcplus-data_5.3.1_all.deb /tmp/
RUN chmod a+r /tmp/*.deb && apt-get update \
	&& apt-get install --yes --no-install-recommends curl xauth xvfb libgl1-mesa-dri libsndfile1 /tmp/*.deb \
	&& rm -rf /var/lib/apt/lists/* /tmp/*.deb \
	&& useradd --create-home qlc
COPY start.sh /
USER qlc
CMD ["/start.sh"]
