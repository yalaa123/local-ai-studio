import QtQuick
import QtQuick3D
import QtQuick3D.AssetUtils
import QtQuick3D.Helpers

Item {
    id: root
    property url modelUrl
    property color background: "#21252d"
    property color hintColor: "#8d95a5"

    View3D {
        id: view
        anchors.fill: parent
        environment: SceneEnvironment {
            clearColor: root.background
            backgroundMode: root.background.a > 0 ? SceneEnvironment.Color : SceneEnvironment.Transparent
            antialiasingMode: SceneEnvironment.MSAA
            antialiasingQuality: SceneEnvironment.High
        }
        Node {
            id: origin
            objectName: "origin"
            PerspectiveCamera { id: camera; z: 3; clipNear: 0.01; clipFar: 1000 }
        }
        DirectionalLight { eulerRotation: Qt.vector3d(-30, -30, 0); brightness: 1.6 }
        DirectionalLight { eulerRotation: Qt.vector3d(-10, 150, 0); brightness: 0.7 }
        RuntimeLoader {
            id: loader
            source: root.modelUrl
            onBoundsChanged: {
                var c = Qt.vector3d((bounds.minimum.x + bounds.maximum.x) / 2,
                                    (bounds.minimum.y + bounds.maximum.y) / 2,
                                    (bounds.minimum.z + bounds.maximum.z) / 2)
                var size = Math.max(bounds.maximum.x - bounds.minimum.x,
                                    bounds.maximum.y - bounds.minimum.y,
                                    bounds.maximum.z - bounds.minimum.z)
                loader.position = Qt.vector3d(-c.x, -c.y, -c.z)
                origin.eulerRotation = Qt.vector3d(0, 0, 0)
                camera.z = Math.max(size, 0.001) * 1.9
            }
        }
    }
    OrbitCameraController { anchors.fill: parent; origin: origin; camera: camera }
    Text {
        anchors { bottom: parent.bottom; horizontalCenter: parent.horizontalCenter; margins: 8 }
        text: loader.status === RuntimeLoader.Error ? "This 3D model could not be shown. Press Open file."
              : "Drag to spin, scroll to zoom"
        color: root.hintColor
        font.pixelSize: 12
    }
}
