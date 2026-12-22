classdef ReconstructionGridTest < matlab.unittest.TestCase
% Tests the Fourier reconstruction grid and plane-wave delays.
%
% Run from the repository root with
%
%     matlab -batch "addpath(pwd); addpath('tests/matlab'); runtests('ReconstructionGridTest')"

    methods (Test)
        function depthAxisSpansTheReceiveWindow(testCase)
            for startDepthMm = [0, 5]
                ReceiveSpec = effusive.sequences.configureReceiveSpec( ...
                    128, 128, 15.625, 0, 1540, 'BS100BW', 100, startDepthMm, ...
                    12, 3, 100, 84, 1, nan(1, 8), 4);
                [~, ~, ReconSpec] = effusive.echoframe.initializeImageReconstruction( ...
                    testCase.probe(), testCase.transmit(), ReceiveSpec, testCase.recon());
                testCase.verifyEqual(ReconSpec.zAxis(1), startDepthMm, 'AbsTol', 1e-12);
                testCase.verifyEqual(ReconSpec.zAxis(end), ReceiveSpec.actualEndDepthMm, ...
                    'AbsTol', 1e-12);
            end
        end

        function planewaveDelaysNeedNoTransmittingElement(testCase)
            % The delays are given on every element, so the fit does not change.
            ReceiveSpec = effusive.sequences.configureReceiveSpec( ...
                128, 128, 15.625, 0, 1540, 'BS100BW', 100, 0, ...
                12, 3, 100, 84, 1, nan(1, 8), 4);
            [~, ~, full] = effusive.echoframe.initializeImageReconstruction( ...
                testCase.probe(), testCase.transmit(), ReceiveSpec, testCase.recon());
            for active = [0, 1]
                TransmitSpec = testCase.transmit();
                TransmitSpec.apodization = [ones(active, 1); zeros(128 - active, 1)];
                [~, ~, ReconSpec] = effusive.echoframe.initializeImageReconstruction( ...
                    testCase.probe(), TransmitSpec, ReceiveSpec, testCase.recon());
                testCase.verifyEqual(ReconSpec.planewaveDelays, full.planewaveDelays, ...
                    'RelTol', 1e-6);
            end
        end
    end

    methods (Access = private)
        function ProbeSpec = probe(~)
            ProbeSpec = struct('nElementsX', 128, 'pitchX', 1e-4);
        end

        function TransmitSpec = transmit(~)
            % Three plane waves at -5, 0 and 5 degrees, delays in seconds.
            angles = [-5, 0, 5];
            positions = ((0:127) - 63.5)' * 1e-4;
            delays = positions * sind(angles) / 1540;
            delays = delays - min(delays, [], 1);
            TransmitSpec = struct( ...
                'steerX', angles, ...
                'transmitDelays', reshape(delays, 128, 1, 3), ...
                'apodization', ones(128, 1));
        end

        function ReconSpec = recon(~)
            ReconSpec = struct('method', 'Fourier', 'c0', single(1540), 'nDims', 2, ...
                'extra_voxels_z', 0, 'extra_voxels_x', 0);
        end
    end
end
