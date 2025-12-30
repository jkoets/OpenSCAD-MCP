"""
OpenSCAD MCP Server

An MCP server that enables LLMs to create and manipulate 3D models using OpenSCAD.
OpenSCAD's code-based CSG approach maps naturally to how LLMs describe geometry.
"""

import base64
import json
import subprocess
import tempfile
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ConfigDict

# ============================================================================
# Configuration
# ============================================================================

# OpenSCAD executable path - adjust if needed
OPENSCAD_PATH = r"C:\Program Files\OpenSCAD\openscad.exe"

# Default workspace for .scad files
DEFAULT_WORKSPACE = Path(__file__).parent.parent.parent / "workspace"

# Ensure workspace exists
DEFAULT_WORKSPACE.mkdir(parents=True, exist_ok=True)

# ============================================================================
# Initialize MCP Server
# ============================================================================

mcp = FastMCP("openscad_mcp")

# ============================================================================
# Pydantic Models for Input Validation (used with params: style)
# ============================================================================

class ExportFormat(str, Enum):
    """Supported export formats."""
    STL = "stl"
    OFF = "off"
    AMF = "amf"
    THREE_MF = "3mf"
    DXF = "dxf"
    SVG = "svg"
    PNG = "png"


class CreateModelInput(BaseModel):
    """Input for creating a new OpenSCAD model."""
    model_config = ConfigDict(str_strip_whitespace=True)
    
    name: str = Field(
        ..., 
        description="Name for the model file (without .scad extension)",
        min_length=1,
        max_length=100
    )
    code: str = Field(
        ..., 
        description="OpenSCAD code defining the 3D model"
    )
    overwrite: bool = Field(
        default=False,
        description="Whether to overwrite if file already exists"
    )


class UpdateModelInput(BaseModel):
    """Input for updating an existing OpenSCAD model."""
    model_config = ConfigDict(str_strip_whitespace=True)
    
    name: str = Field(
        ..., 
        description="Name of the model file to update (without .scad extension)",
        min_length=1
    )
    code: str = Field(
        ..., 
        description="New OpenSCAD code for the model"
    )


class RenderPreviewInput(BaseModel):
    """Input for rendering a preview image of a model."""
    model_config = ConfigDict(str_strip_whitespace=True)
    
    name: str = Field(
        ..., 
        description="Name of the model file to render (without .scad extension)"
    )
    width: int = Field(
        default=800,
        description="Width of the preview image in pixels",
        ge=100,
        le=4096
    )
    height: int = Field(
        default=600,
        description="Height of the preview image in pixels",
        ge=100,
        le=4096
    )
    camera: Optional[str] = Field(
        default=None,
        description="Camera position as 'eye_x,eye_y,eye_z,center_x,center_y,center_z' or 'translate_x,translate_y,translate_z,rot_x,rot_y,rot_z,dist' for rotation mode"
    )
    colorscheme: str = Field(
        default="Tomorrow Night",
        description="Color scheme for rendering (e.g., 'Cornfield', 'Sunset', 'Tomorrow Night', 'DeepOcean')"
    )


class ExportModelInput(BaseModel):
    """Input for exporting a model to various formats."""
    model_config = ConfigDict(str_strip_whitespace=True)
    
    name: str = Field(
        ..., 
        description="Name of the model file to export (without .scad extension)"
    )
    format: ExportFormat = Field(
        default=ExportFormat.STL,
        description="Export format (stl, off, amf, 3mf, dxf, svg, png)"
    )
    output_name: Optional[str] = Field(
        default=None,
        description="Custom name for the output file (without extension). Defaults to model name."
    )


class GetModelInput(BaseModel):
    """Input for retrieving model source code."""
    model_config = ConfigDict(str_strip_whitespace=True)
    
    name: str = Field(
        ..., 
        description="Name of the model file (without .scad extension)"
    )


class RenderCodeInput(BaseModel):
    """Input for rendering OpenSCAD code directly without saving."""
    model_config = ConfigDict(str_strip_whitespace=True)
    
    code: str = Field(
        ..., 
        description="OpenSCAD code to render"
    )
    width: int = Field(
        default=800,
        description="Width of the preview image in pixels",
        ge=100,
        le=4096
    )
    height: int = Field(
        default=600,
        description="Height of the preview image in pixels",
        ge=100,
        le=4096
    )
    camera: Optional[str] = Field(
        default=None,
        description="Camera position string"
    )
    colorscheme: str = Field(
        default="Tomorrow Night",
        description="Color scheme for rendering"
    )


# ============================================================================
# Helper Functions
# ============================================================================

def get_model_path(name: str) -> Path:
    """Get the full path for a model file."""
    # Sanitize the name
    safe_name = "".join(c for c in name if c.isalnum() or c in "._-")
    if not safe_name.endswith(".scad"):
        safe_name += ".scad"
    return DEFAULT_WORKSPACE / safe_name


def run_openscad(args: list[str], timeout: int = 120) -> tuple[bool, str]:
    """
    Run OpenSCAD with the given arguments.
    
    Returns (success, message) tuple.
    """
    if not Path(OPENSCAD_PATH).exists():
        return False, f"OpenSCAD not found at {OPENSCAD_PATH}. Please update OPENSCAD_PATH in server.py"
    
    cmd = [OPENSCAD_PATH] + args
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(DEFAULT_WORKSPACE)
        )
        
        # OpenSCAD writes warnings/errors to stderr even on success
        output = result.stdout + result.stderr
        
        if result.returncode == 0:
            return True, output if output else "Success"
        else:
            return False, f"OpenSCAD error (code {result.returncode}): {output}"
            
    except subprocess.TimeoutExpired:
        return False, f"OpenSCAD timed out after {timeout} seconds"
    except Exception as e:
        return False, f"Error running OpenSCAD: {str(e)}"


# ============================================================================
# MCP Tools - Using individual parameters for better client compatibility
# ============================================================================

@mcp.tool(
    name="openscad_create_model",
    annotations={
        "title": "Create OpenSCAD Model",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
        "openWorldHint": False
    }
)
async def create_model(
    name: str,
    code: str,
    overwrite: bool = False
) -> str:
    """
    Create a new OpenSCAD model file.

    Creates a .scad file with the provided OpenSCAD code. The model can then
    be rendered to preview images or exported to STL and other formats.

    Example code for a simple cube with rounded edges:
    ```
    $fn = 32;
    minkowski() {
        cube([10, 10, 5], center=true);
        sphere(r=1);
    }
    ```

    Args:
        params: CreateModelInput containing name, code, and overwrite flag
        
    Returns:
        JSON with status and file path, or error message
    """
    model_path = get_model_path(name)
    
    if model_path.exists() and not overwrite:
        return json.dumps({
            "success": False,
            "error": f"Model '{name}' already exists. Set overwrite=True to replace it."
        })
    
    try:
        model_path.write_text(code, encoding="utf-8")
        return json.dumps({
            "success": True,
            "message": f"Created model '{name}'",
            "path": str(model_path),
            "size_bytes": len(code)
        })
    except Exception as e:
        return json.dumps({
            "success": False,
            "error": f"Failed to create model: {str(e)}"
        })


@mcp.tool(
    name="openscad_update_model",
    annotations={
        "title": "Update OpenSCAD Model",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def update_model(
    name: str,
    code: str
) -> str:
    """
    Update an existing OpenSCAD model with new code.
    
    Replaces the entire content of the model file. Use get_model first
    to retrieve current code if you need to make incremental changes.
    
    Args:
        params: UpdateModelInput containing model name and new code
        
    Returns:
        JSON with status and file info, or error message
    """
    model_path = get_model_path(name)
    
    if not model_path.exists():
        return json.dumps({
            "success": False,
            "error": f"Model '{name}' not found. Use create_model to create it first."
        })
    
    try:
        # Keep a backup of old code for the response
        old_size = model_path.stat().st_size
        
        model_path.write_text(code, encoding="utf-8")
        
        return json.dumps({
            "success": True,
            "message": f"Updated model '{name}'",
            "path": str(model_path),
            "old_size_bytes": old_size,
            "new_size_bytes": len(code)
        })
    except Exception as e:
        return json.dumps({
            "success": False,
            "error": f"Failed to update model: {str(e)}"
        })


@mcp.tool(
    name="openscad_render_preview",
    annotations={
        "title": "Render Preview Image",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def render_preview(
    name: str,
    width: int = 800,
    height: int = 600,
    camera: Optional[str] = None,
    colorscheme: str = "Tomorrow Night"
) -> str:
    """
    Render a preview image of an OpenSCAD model.
    
    Generates a PNG image of the model from the current camera angle.
    The image is returned as base64-encoded data that can be displayed.
    
    Camera can be specified in two formats:
    - Eye/center mode: "eye_x,eye_y,eye_z,center_x,center_y,center_z"
    - Rotation mode: "translate_x,translate_y,translate_z,rot_x,rot_y,rot_z,distance"
    
    Args:
        params: RenderPreviewInput with model name, dimensions, and camera settings
        
    Returns:
        JSON with base64 image data and metadata, or error message
    """
    model_path = get_model_path(name)
    
    if not model_path.exists():
        return json.dumps({
            "success": False,
            "error": f"Model '{name}' not found."
        })
    
    # Create temp file for output
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        output_path = tmp.name
    
    try:
        args = [
            "-o", output_path,
            f"--imgsize={width},{height}",
            f"--colorscheme={colorscheme}",
            "--render",  # Full render for accurate preview
            str(model_path)
        ]
        
        if camera:
            args.insert(0, f"--camera={camera}")
        
        success, message = run_openscad(args)
        
        if not success:
            return json.dumps({
                "success": False,
                "error": message
            })
        
        # Read and encode the image
        if Path(output_path).exists():
            image_data = Path(output_path).read_bytes()
            base64_image = base64.b64encode(image_data).decode("utf-8")
            
            return json.dumps({
                "success": True,
                "message": f"Rendered preview of '{name}'",
                "width": width,
                "height": height,
                "format": "png",
                "image_base64": base64_image,
                "openscad_output": message
            })
        else:
            return json.dumps({
                "success": False,
                "error": "Render completed but output file not found"
            })
            
    finally:
        # Clean up temp file
        try:
            Path(output_path).unlink(missing_ok=True)
        except:
            pass


@mcp.tool(
    name="openscad_render_code",
    annotations={
        "title": "Render Code Directly",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def render_code(
    code: str,
    width: int = 800,
    height: int = 600,
    camera: Optional[str] = None,
    colorscheme: str = "Tomorrow Night"
) -> str:
    """
    Render OpenSCAD code directly without saving to a file.
    
    Useful for quick previews and experimentation without cluttering
    the workspace with temporary files.
    
    Args:
        params: RenderCodeInput with OpenSCAD code and render settings
        
    Returns:
        JSON with base64 image data and metadata, or error message
    """
    # Create temp files for input and output
    with tempfile.NamedTemporaryFile(suffix=".scad", delete=False, mode="w") as tmp_in:
        tmp_in.write(code)
        input_path = tmp_in.name
    
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp_out:
        output_path = tmp_out.name
    
    try:
        args = [
            "-o", output_path,
            f"--imgsize={width},{height}",
            f"--colorscheme={colorscheme}",
            "--render",
            input_path
        ]
        
        if camera:
            args.insert(0, f"--camera={camera}")
        
        success, message = run_openscad(args)
        
        if not success:
            return json.dumps({
                "success": False,
                "error": message
            })
        
        if Path(output_path).exists():
            image_data = Path(output_path).read_bytes()
            base64_image = base64.b64encode(image_data).decode("utf-8")
            
            return json.dumps({
                "success": True,
                "message": "Rendered code preview",
                "width": width,
                "height": height,
                "format": "png",
                "image_base64": base64_image,
                "openscad_output": message
            })
        else:
            return json.dumps({
                "success": False,
                "error": "Render completed but output file not found"
            })
            
    finally:
        try:
            Path(input_path).unlink(missing_ok=True)
            Path(output_path).unlink(missing_ok=True)
        except:
            pass


@mcp.tool(
    name="openscad_export",
    annotations={
        "title": "Export Model",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def export_model(
    name: str,
    format: str = "stl",
    output_name: Optional[str] = None
) -> str:
    """
    Export an OpenSCAD model to STL or other formats.
    
    Supported formats:
    - stl: Standard mesh format for 3D printing
    - off: Object File Format
    - amf: Additive Manufacturing File Format
    - 3mf: 3D Manufacturing Format
    - dxf: 2D export (for 2D projections)
    - svg: 2D vector export
    - png: Rendered image
    
    Args:
        params: ExportModelInput with model name, format, and optional output name
        
    Returns:
        JSON with export path and metadata, or error message
    """
    model_path = get_model_path(name)
    
    if not model_path.exists():
        return json.dumps({
            "success": False,
            "error": f"Model '{name}' not found."
        })
    
    # Determine output filename
    out_name = output_name or name
    safe_output = "".join(c for c in out_name if c.isalnum() or c in "._-")
    output_path = DEFAULT_WORKSPACE / f"{safe_output}.{format}"
    
    args = [
        "-o", str(output_path),
        str(model_path)
    ]
    
    success, message = run_openscad(args, timeout=300)  # Longer timeout for complex exports
    
    if not success:
        return json.dumps({
            "success": False,
            "error": message
        })
    
    if output_path.exists():
        file_size = output_path.stat().st_size
        return json.dumps({
            "success": True,
            "message": f"Exported '{name}' to {format}",
            "path": str(output_path),
            "format": format,
            "size_bytes": file_size,
            "openscad_output": message
        })
    else:
        return json.dumps({
            "success": False,
            "error": "Export completed but output file not found"
        })


@mcp.tool(
    name="openscad_get_model",
    annotations={
        "title": "Get Model Source Code",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def get_model(name: str) -> str:
    """
    Retrieve the source code of an OpenSCAD model.
    
    Returns the full .scad file contents for review or modification.
    
    Args:
        params: GetModelInput with model name
        
    Returns:
        JSON with model code and metadata, or error message
    """
    model_path = get_model_path(name)
    
    if not model_path.exists():
        return json.dumps({
            "success": False,
            "error": f"Model '{name}' not found."
        })
    
    try:
        code = model_path.read_text(encoding="utf-8")
        stats = model_path.stat()
        
        return json.dumps({
            "success": True,
            "name": name,
            "path": str(model_path),
            "code": code,
            "size_bytes": stats.st_size,
            "modified": datetime.fromtimestamp(stats.st_mtime).isoformat()
        })
    except Exception as e:
        return json.dumps({
            "success": False,
            "error": f"Failed to read model: {str(e)}"
        })


@mcp.tool(
    name="openscad_list_models",
    annotations={
        "title": "List Models",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def list_models() -> str:
    """
    List all OpenSCAD models in the workspace.
    
    Returns a list of all .scad files with their sizes and modification times.
    
    Returns:
        JSON with list of models and metadata
    """
    models = []
    
    for scad_file in DEFAULT_WORKSPACE.glob("*.scad"):
        stats = scad_file.stat()
        models.append({
            "name": scad_file.stem,
            "filename": scad_file.name,
            "size_bytes": stats.st_size,
            "modified": datetime.fromtimestamp(stats.st_mtime).isoformat()
        })
    
    # Sort by modification time, newest first
    models.sort(key=lambda x: x["modified"], reverse=True)
    
    return json.dumps({
        "success": True,
        "workspace": str(DEFAULT_WORKSPACE),
        "count": len(models),
        "models": models
    })


@mcp.tool(
    name="openscad_delete_model",
    annotations={
        "title": "Delete Model",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def delete_model(name: str) -> str:
    """
    Delete an OpenSCAD model from the workspace.
    
    This permanently removes the .scad file. Exported files (STL, etc.)
    are not affected.
    
    Args:
        params: GetModelInput with model name
        
    Returns:
        JSON with deletion status
    """
    model_path = get_model_path(name)
    
    if not model_path.exists():
        return json.dumps({
            "success": False,
            "error": f"Model '{name}' not found."
        })
    
    try:
        model_path.unlink()
        return json.dumps({
            "success": True,
            "message": f"Deleted model '{name}'",
            "path": str(model_path)
        })
    except Exception as e:
        return json.dumps({
            "success": False,
            "error": f"Failed to delete model: {str(e)}"
        })


@mcp.tool(
    name="openscad_get_info",
    annotations={
        "title": "Get OpenSCAD Info",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False
    }
)
async def get_info() -> str:
    """
    Get information about the OpenSCAD installation and workspace.
    
    Returns version info, workspace path, and available color schemes.
    
    Returns:
        JSON with OpenSCAD configuration info
    """
    # Get OpenSCAD version
    success, version_output = run_openscad(["--version"], timeout=10)
    
    # Get available color schemes
    success_cs, colorschemes_output = run_openscad(["--list-color-schemes"], timeout=10)
    
    colorschemes = []
    if success_cs:
        colorschemes = [line.strip() for line in colorschemes_output.split('\n') if line.strip()]
    
    return json.dumps({
        "success": True,
        "openscad_path": OPENSCAD_PATH,
        "openscad_exists": Path(OPENSCAD_PATH).exists(),
        "version": version_output.strip() if success else "Unable to get version",
        "workspace": str(DEFAULT_WORKSPACE),
        "workspace_exists": DEFAULT_WORKSPACE.exists(),
        "colorschemes": colorschemes
    })


# ============================================================================
# Main Entry Point
# ============================================================================

def main():
    """Run the MCP server."""
    mcp.run()


if __name__ == "__main__":
    main()
