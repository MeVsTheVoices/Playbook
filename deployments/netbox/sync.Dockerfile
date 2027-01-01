# netbox-sync: the NetBox image plus the Playbook importer (see deployments/netbox/sync.sh).
# Build from the repository root: docker build -f deployments/netbox/sync.Dockerfile -t playbook-netbox-sync .
ARG NETBOX_IMAGE=docker.io/netboxcommunity/netbox:v4.7.8-5.1.2
FROM ${NETBOX_IMAGE}
COPY --chmod=0755 deployments/netbox/sync.sh /opt/playbook/sync.sh
COPY --chmod=0644 deployments/netbox/sync_enabled.py /opt/playbook/sync_enabled.py
COPY --chmod=0644 scripts/netbox_import_nodes.py /opt/playbook/netbox_import_nodes.py
COPY --chmod=0644 scripts/netbox_pi_ports.json /opt/playbook/netbox_pi_ports.json
CMD ["/opt/playbook/sync.sh"]
