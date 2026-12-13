using System;
using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Media.Media3D;

// Used only during a drag. All buffers are owned by WPF before the next Blender request.
public static class WardrobeTurn {
    public static Model3DGroup Load(string file) {
        var scene = new Model3DGroup();
        scene.Children.Add(new AmbientLight(Color.FromRgb(161, 161, 171)));
        scene.Children.Add(new DirectionalLight(Color.FromRgb(120, 118, 113), new Vector3D(.4, -1, -.65)));
        using (var reader = new BinaryReader(new MemoryStream(File.ReadAllBytes(file)))) {
            while (reader.BaseStream.Position < reader.BaseStream.Length) {
                int count = reader.ReadInt32(), w = reader.ReadInt32(), h = reader.ReadInt32();
                if (count <= 0 || count % 3 != 0 || w <= 0 || h <= 0 || w > 256 || h > 256 ||
                    32L * count + 4L * w * h > reader.BaseStream.Length - reader.BaseStream.Position)
                    throw new InvalidDataException("Invalid turntable mesh");
                var image = BitmapSource.Create(w,h,96,96,PixelFormats.Bgra32,null,reader.ReadBytes(w*h*4),4*w);
                var brush = new ImageBrush(image) { TileMode=TileMode.Tile, ViewportUnits=BrushMappingMode.Absolute,
                                                    Viewport=new Rect(0,0,1,1) };
                var positions = new Point3DCollection(count);
                var normals = new Vector3DCollection(count);
                var uv = new PointCollection(count);
                for (int i = 0; i < count; ++i) {
                    positions.Add(new Point3D(reader.ReadSingle(), reader.ReadSingle(), reader.ReadSingle()));
                    uv.Add(new Point(reader.ReadSingle(), reader.ReadSingle()));
                    normals.Add(new Vector3D(reader.ReadSingle(), reader.ReadSingle(), reader.ReadSingle()));
                }
                var mesh = new MeshGeometry3D { Positions=positions, TextureCoordinates=uv, Normals=normals };
                var material = new DiffuseMaterial(brush);
                scene.Children.Add(new GeometryModel3D(mesh, material));
            }
        }
        scene.Freeze();
        return scene;
    }
}
