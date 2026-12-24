"""Read-only MCP stdio server, one isolated evidence session per process."""
import os
from .investigation import InvestigationTools

def create_server():
    from mcp.server.fastmcp import FastMCP
    server = FastMCP("CloudGuardian", log_level="WARNING")
    session = None

    def tools():
        nonlocal session
        if session is None:
            session = InvestigationTools(os.getenv("CG_MCP_SOURCE", "demo"))
        return session

    @server.tool()
    def list_deployments() -> dict:
        """Discover exact namespace/name identifiers. Call before investigating."""
        return tools().list_deployments()

    @server.tool()
    def get_cpu_metrics(deployment: str) -> dict:
        """Read historical CPU statistics for one deployment."""
        return tools().get_cpu_metrics(deployment)

    @server.tool()
    def get_memory_metrics(deployment: str) -> dict:
        """Read historical memory statistics for one deployment."""
        return tools().get_memory_metrics(deployment)

    @server.tool()
    def get_hpa_config(deployment: str) -> dict:
        """Check utilization-based HPA dependencies."""
        return tools().get_hpa_config(deployment)

    @server.tool()
    def get_container_health(deployment: str) -> dict:
        """Check readiness, restarts and throttling."""
        return tools().get_container_health(deployment)

    @server.tool()
    def calculate_recommendation(deployment: str) -> dict:
        """Calculate sizing after all four evidence tools have been called."""
        return tools().calculate_recommendation(deployment)

    @server.tool()
    def validate_recommendation(deployment: str) -> dict:
        """Validate the proposal against observed evidence and deterministic guardrails."""
        return tools().validate_recommendation(deployment)

    @server.tool()
    def generate_yaml_patch(deployment: str) -> dict:
        """Retrieve exact request-only YAML after validation. Does not mutate the cluster."""
        return tools().generate_yaml_patch(deployment)

    return server

if __name__ == "__main__":
    create_server().run(transport="stdio")
