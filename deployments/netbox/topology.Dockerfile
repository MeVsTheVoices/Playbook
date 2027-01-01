ARG NETBOX_BASE_IMAGE=docker.io/netboxcommunity/netbox:v4.7.8-5.1.2
FROM ${NETBOX_BASE_IMAGE}

USER root
RUN /usr/local/bin/uv pip install \
      --python /opt/netbox/venv/bin/python \
      netbox-device-view==0.8.0 \
      netbox-inventory==2.7.2 \
      netbox-labels==0.5.2 \
      netbox-topology-views==5.0.3 \
    && mkdir -p /opt/netbox/netbox/static/netbox_topology_views/img \
    && cp -a /opt/netbox/venv/lib/python*/site-packages/netbox_topology_views/static/netbox_topology_views/. \
      /opt/netbox/netbox/static/netbox_topology_views/ \
    && cp -a /opt/netbox/venv/lib/python*/site-packages/netbox_labels/static/. \
      /opt/netbox/netbox/static/ \
    && cp -a /opt/netbox/venv/lib/python*/site-packages/netbox_device_view/static/. \
      /opt/netbox/netbox/static/ \
    && chown netbox:root /opt/netbox/netbox/static/netbox_topology_views/img

COPY deployments/netbox/plugins.py /etc/netbox/config/plugins.py

USER netbox:root
