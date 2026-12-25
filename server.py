from mcp.server.fastmcp import FastMCP

from storage import list_files, read_file, write_file

server = FastMCP("scratch")
for function in (list_files, read_file, write_file):
    server.tool()(function)
if __name__ == "__main__":
    server.run(transport="stdio")
